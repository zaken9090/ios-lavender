#import <UIKit/UIKit.h>
#import <arpa/inet.h>
#import <errno.h>
#import <fcntl.h>
#import <ifaddrs.h>
#import <mach/mach.h>
#import <netinet/in.h>
#import <objc/message.h>
#import <sys/socket.h>
#import <sys/stat.h>
#import <sys/sysctl.h>
#import <unistd.h>
#import <zlib.h>

#define LV_RGB(r, g, b) [UIColor colorWithRed:(r)/255.0 green:(g)/255.0 blue:(b)/255.0 alpha:1]
static NSString *const kAppsDir = @"/private/var/mobile/Applications";

static NSMutableString *gWebLog;
static void (^gOnLog)(NSString *);
static UILabel *gPcBadge;

static void wlog(NSString *s) {
    if (!gWebLog) gWebLog = [NSMutableString string];
    @synchronized(gWebLog) {
        [gWebLog appendString:s];
        if (gWebLog.length > 32768) {
            [gWebLog deleteCharactersInRange:NSMakeRange(0, gWebLog.length - 24576)];
        }
    }
    if (gOnLog) dispatch_async(dispatch_get_main_queue(), ^{ gOnLog(s); });
}

static uint16_t u16(const uint8_t *p) { return (uint16_t)p[0] | ((uint16_t)p[1] << 8); }
static uint32_t u32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static NSData *inflateRaw(const uint8_t *src, size_t slen, size_t dlen) {
    NSMutableData *out = [NSMutableData dataWithLength:dlen];
    z_stream z = {0};
    z.next_in = (Bytef *)src;
    z.avail_in = (uInt)slen;
    z.next_out = out.mutableBytes;
    z.avail_out = (uInt)dlen;
    if (inflateInit2(&z, -MAX_WBITS) != Z_OK) return nil;
    int r = inflate(&z, Z_FINISH);
    inflateEnd(&z);
    return (r == Z_STREAM_END || r == Z_OK) ? out : nil;
}

static id lsWorkspace(void) {
    return ((id(*)(id, SEL))objc_msgSend)(NSClassFromString(@"LSApplicationWorkspace"), NSSelectorFromString(@"defaultWorkspace"));
}

static BOOL registerApp(NSString *path, NSString *type) {
    NSMutableDictionary *d = [NSMutableDictionary dictionaryWithContentsOfFile:[path stringByAppendingPathComponent:@"Info.plist"]];
    if (!d) return NO;
    d[@"ApplicationType"] = type;
    d[@"Path"] = path;
    d[@"BundleName"] = path.lastPathComponent;
    d[@"CodeInfoIdentifier"] = d[@"CFBundleIdentifier"] ?: @"com.lavender.app";
    d[@"IsDemotedApp"] = @NO;
    d[@"IsUpgradeable"] = @NO;
    return ((BOOL(*)(id, SEL, id))objc_msgSend)(lsWorkspace(), NSSelectorFromString(@"registerApplicationDictionary:"), d);
}

static void uninstallAppAtPath(NSString *path) {
    ((BOOL(*)(id, SEL, id))objc_msgSend)(lsWorkspace(), NSSelectorFromString(@"unregisterApplication:"), [NSURL fileURLWithPath:path]);
    [NSFileManager.defaultManager removeItemAtPath:path error:nil];
}

static NSString *installIPA(NSURL *url, NSMutableString *log) {
    [url startAccessingSecurityScopedResource];
    NSData *d = [NSData dataWithContentsOfURL:url options:NSDataReadingMappedIfSafe error:nil];
    [url stopAccessingSecurityScopedResource];
    if (d.length < 22) {
        [log appendString:@"ERR: empty or invalid IPA\n"];
        return nil;
    }
    const uint8_t *b = d.bytes;
    size_t len = d.length;
    ssize_t eocd = -1;
    for (ssize_t i = (ssize_t)len - 22; i >= 0 && i >= (ssize_t)len - 65557; i--) {
        if (u32(b + i) == 0x06054b50) { eocd = i; break; }
    }
    if (eocd < 0) {
        [log appendString:@"ERR: ZIP EOCD not found\n"];
        return nil;
    }
    uint16_t cnt = u16(b + eocd + 10);
    size_t off = u32(b + eocd + 16), files = 0;
    NSFileManager *fm = NSFileManager.defaultManager;
    [fm createDirectoryAtPath:kAppsDir withIntermediateDirectories:YES attributes:nil error:nil];
    NSString *appRoot = nil;

    for (uint16_t k = 0; k < cnt && off + 46 <= len; k++) {
        if (u32(b + off) != 0x02014b50) break;
        uint16_t meth = u16(b + off + 10);
        uint16_t nl = u16(b + off + 28), xl = u16(b + off + 30), cl = u16(b + off + 32);
        uint32_t csz = u32(b + off + 20), usz = u32(b + off + 24), lo = u32(b + off + 42);
        if (off + 46 + nl > len) break;
        NSString *name = [[NSString alloc] initWithBytes:b + off + 46 length:nl encoding:NSUTF8StringEncoding];
        off += 46 + nl + xl + cl;
        if (!name || ![name hasPrefix:@"Payload/"] || [name containsString:@".."]) continue;
        NSString *rel = [name substringFromIndex:8];
        NSRange r = [rel rangeOfString:@".app/"];
        if (r.location == NSNotFound) continue;
        if (!appRoot) {
            appRoot = [kAppsDir stringByAppendingPathComponent:[rel substringToIndex:r.location + 4]];
            [fm removeItemAtPath:appRoot error:nil];
        }
        NSString *dst = [kAppsDir stringByAppendingPathComponent:rel];
        if ([name hasSuffix:@"/"]) {
            [fm createDirectoryAtPath:dst withIntermediateDirectories:YES attributes:nil error:nil];
            continue;
        }
        if (lo + 30 > len || u32(b + lo) != 0x04034b50) continue;
        size_t doff = lo + 30 + u16(b + lo + 26) + u16(b + lo + 28);
        if (doff + csz > len || (meth == 0 && usz != csz)) continue;
        NSData *fd = (meth == 0) ? [NSData dataWithBytesNoCopy:(void *)(b + doff) length:usz freeWhenDone:NO]
                                 : (meth == 8 ? inflateRaw(b + doff, csz, usz) : nil);
        if (!fd) continue;
        [fm createDirectoryAtPath:dst.stringByDeletingLastPathComponent withIntermediateDirectories:YES attributes:nil error:nil];
        [fd writeToFile:dst atomically:NO];
        if ([dst hasSuffix:@".dylib"]) chmod(dst.fileSystemRepresentation, 0755);
        files++;
    }
    if (!appRoot) {
        [log appendString:@"ERR: no Payload/*.app found\n"];
        return nil;
    }
    NSDictionary *info = [NSDictionary dictionaryWithContentsOfFile:[appRoot stringByAppendingPathComponent:@"Info.plist"]];
    NSString *exe = info[@"CFBundleExecutable"];
    NSString *bid = info[@"CFBundleIdentifier"] ?: @"?";
    if (exe) {
        NSString *exePath = [appRoot stringByAppendingPathComponent:exe];
        chmod(exePath.fileSystemRepresentation, 0755);
        NSData *hdr = [NSData dataWithContentsOfFile:exePath options:NSDataReadingMappedIfSafe error:nil];
        if (hdr.length >= 32) {
            const uint32_t *m = hdr.bytes;
            if (m[0] == 0xfeedfacf) {
                uint32_t cputype = m[1], subtype = m[2] & 0x00ffffffu;
                if (cputype == 0x0100000cu && subtype == 2) {
                    [log appendString:@"WARN: executable is arm64e (this device runs plain arm64)\n"];
                } else if (cputype != 0x0100000cu) {
                    [log appendFormat:@"WARN: unexpected cputype 0x%x\n", cputype];
                }
                uint32_t ncmds = m[4];
                size_t p = 32;
                for (uint32_t i = 0; i < ncmds && p + 8 <= hdr.length; i++) {
                    const uint32_t *lc = (const uint32_t *)((const uint8_t *)hdr.bytes + p);
                    uint32_t cmd = lc[0], cmdsize = lc[1];
                    if (cmdsize < 8 || p + cmdsize > hdr.length) break;
                    if (cmd == 0x2c && cmdsize >= 24 && lc[4] != 0) {
                        [log appendString:@"WARN: binary reports encrypted LC_ENCRYPTION_INFO_64 (cryptid != 0)\n"];
                    }
                    p += cmdsize;
                }
            }
        }
    }
    NSString *fwDir = [appRoot stringByAppendingPathComponent:@"Frameworks"];
    for (NSString *entry in [fm contentsOfDirectoryAtPath:fwDir error:nil]) {
        if ([entry hasSuffix:@".framework"]) {
            NSString *fd = [fwDir stringByAppendingPathComponent:entry];
            NSDictionary *fi = [NSDictionary dictionaryWithContentsOfFile:[fd stringByAppendingPathComponent:@"Info.plist"]];
            NSString *fexe = fi[@"CFBundleExecutable"];
            if (fexe) chmod([fd stringByAppendingPathComponent:fexe].fileSystemRepresentation, 0755);
        }
    }
    [fm removeItemAtPath:[appRoot stringByAppendingPathComponent:@"embedded.mobileprovision"] error:nil];
    BOOL ok = registerApp(appRoot, @"System");
    [log appendFormat:@"Extracted %zu files -> %@\nBundleID: %@\nRegister: %@\n", files, appRoot, bid, ok ? @"OK" : @"FAIL"];
    return ok ? bid : nil;
}

static NSString *wifiIP(void) {
    struct ifaddrs *a = NULL;
    if (getifaddrs(&a) != 0) return @"127.0.0.1";
    NSString *ip = @"127.0.0.1";
    for (struct ifaddrs *p = a; p; p = p->ifa_next) {
        if (!p->ifa_addr || p->ifa_addr->sa_family != AF_INET) continue;
        if (!strcmp(p->ifa_name, "en0")) {
            char buf[INET_ADDRSTRLEN];
            inet_ntop(AF_INET, &((struct sockaddr_in *)p->ifa_addr)->sin_addr, buf, sizeof(buf));
            ip = @(buf);
            break;
        }
    }
    freeifaddrs(a);
    return ip;
}

static void sendRes(int fd, int code, const char *ct, NSData *body) {
    char h[256];
    int hl = snprintf(h, sizeof(h),
        "HTTP/1.1 %d OK\r\nContent-Type: %s\r\nContent-Length: %lu\r\nConnection: close\r\n\r\n",
        code, ct, (unsigned long)body.length);
    write(fd, h, hl);
    if (body.length) write(fd, body.bytes, body.length);
}

static NSData *apiStatus(void) {
    UIDevice *dev = UIDevice.currentDevice;
    dev.batteryMonitoringEnabled = YES;
    vm_statistics64_data_t vm;
    mach_msg_type_number_t c = HOST_VM_INFO64_COUNT;
    host_statistics64(mach_host_self(), HOST_VM_INFO64, (host_info64_t)&vm, &c);
    long freeMB = (long)((vm.free_count + vm.inactive_count) * vm_page_size / 1048576);
    NSDictionary *d = @{
        @"ip": wifiIP(),
        @"bat": @((int)(dev.batteryLevel * 100)),
        @"freeMB": @(freeMB),
    };
    return [NSJSONSerialization dataWithJSONObject:d options:0 error:nil];
}

static NSData *apiApps(void) {
    NSMutableArray *arr = [NSMutableArray array];
    NSFileManager *fm = NSFileManager.defaultManager;
    for (NSString *f in [fm contentsOfDirectoryAtPath:kAppsDir error:nil]) {
        if (![f hasSuffix:@".app"]) continue;
        NSDictionary *p = [NSDictionary dictionaryWithContentsOfFile:[[kAppsDir stringByAppendingPathComponent:f] stringByAppendingPathComponent:@"Info.plist"]];
        [arr addObject:@{
            @"dir": f,
            @"name": p[@"CFBundleDisplayName"] ?: p[@"CFBundleName"] ?: f,
            @"bid": p[@"CFBundleIdentifier"] ?: @"?",
            @"ver": p[@"CFBundleShortVersionString"] ?: @""
        }];
    }
    return [NSJSONSerialization dataWithJSONObject:arr options:0 error:nil];
}

static NSData *apiLogs(void) {
    NSMutableString *out = [NSMutableString string];
    @synchronized(gWebLog) {
        [out appendString:@"=== LavenderIPA Log ===\n"];
        [out appendString:(gWebLog ?: @"")];
    }
    NSFileManager *fm = NSFileManager.defaultManager;
    NSString *cd = @"/private/var/mobile/Library/Logs/CrashReporter";
    NSArray *cs = [[fm contentsOfDirectoryAtPath:cd error:nil] sortedArrayUsingSelector:@selector(compare:)];
    if (cs.count) {
        NSString *last = cs.lastObject;
        [out appendFormat:@"\n=== Latest Crash: %@ ===\n", last];
        NSString *t = [NSString stringWithContentsOfFile:[cd stringByAppendingPathComponent:last] encoding:NSUTF8StringEncoding error:nil];
        if (t) [out appendString:(t.length > 4000 ? [t substringToIndex:4000] : t)];
    }
    return [out dataUsingEncoding:NSUTF8StringEncoding];
}

static const char *kWebHTML =
"<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
"<title>LavenderIPA</title><style>"
"body{font:14px -apple-system,sans-serif;background:#0d1117;color:#e6edf3;max-width:760px;margin:0 auto;padding:16px}"
".c{background:#161b22;border:1px solid #30363d;border-radius:12px;padding:14px;margin:12px 0}"
"#dz{border:2px dashed #58a6ff;border-radius:12px;padding:28px;text-align:center;cursor:pointer}"
"button{background:#238636;color:#fff;border:0;border-radius:6px;padding:6px 12px;cursor:pointer;margin-left:6px}"
".del{background:#da3633}pre{background:#010409;padding:10px;border-radius:8px;overflow:auto;max-height:300px;font-size:12px}"
"</style></head><body><h2>LavenderIPA — Wi-Fi Installer</h2><div id=st class=c>Loading...</div>"
"<div class=c><div id=dz onclick=fi.click()>Drag &amp; Drop .ipa here (or click)</div><input id=fi type=file accept=.ipa hidden><div id=up style='margin-top:8px'></div></div>"
"<div class=c><b>Installed Apps</b><div id=apps></div></div>"
"<div class=c><b>Log</b> <button onclick=loadLogs()>Refresh</button><pre id=lg></pre></div>"
"<script>const $=i=>document.getElementById(i);"
"async function loadSt(){const s=await(await fetch('/api/status')).json();"
"$('st').innerHTML=`IP: <b>${s.ip}:8080</b> | Bat: <b>${s.bat}%</b> | Free RAM: <b>${s.freeMB} MB</b>`;}"
"async function loadApps(){const a=await(await fetch('/api/apps')).json();"
"$('apps').innerHTML=a.map(x=>`<div style='margin:6px 0'><b>${x.name}</b> (${x.bid}) ${x.ver}"
"<button onclick=\"fetch('/api/launch?v='+encodeURIComponent('${x.bid}'))\">Open</button>"
"<button class=del onclick=\"delApp('${x.dir}')\">Remove</button></div>`).join('')||'None';}"
"async function delApp(d){if(confirm('Remove '+d+'?')){await fetch('/api/uninstall?v='+encodeURIComponent(d));loadApps();}}"
"async function loadLogs(){$('lg').textContent=await(await fetch('/api/logs')).text();}"
"function send(f){if(!f)return;const x=new XMLHttpRequest();x.open('POST','/api/install');"
"x.upload.onprogress=e=>{$('up').textContent='Uploading '+Math.round(e.loaded*100/e.total)+'%';};"
"x.onload=()=>{$('up').textContent=x.responseText;loadApps();loadLogs();};x.send(f);}"
"dz.ondragover=e=>{e.preventDefault();};dz.ondrop=e=>{e.preventDefault();send(e.dataTransfer.files[0]);};"
"fi.onchange=()=>send(fi.files[0]);loadSt();loadApps();loadLogs();setInterval(()=>{loadSt();loadLogs();},4000);</script></body></html>";

static NSString *qval(NSString *p) {
    NSRange r = [p rangeOfString:@"?v="];
    if (r.location == NSNotFound) return @"";
    return [[p substringFromIndex:r.location + 3] stringByRemovingPercentEncoding] ?: @"";
}

static void markPcConnected(void) {
    dispatch_async(dispatch_get_main_queue(), ^{
        if (!gPcBadge) return;
        gPcBadge.text = @"PC connected (Web UI active)";
        gPcBadge.textColor = LV_RGB(48, 209, 88);
    });
}

static void handleClient(int fd) {
    char h[4096];
    int hl = 0;
    char *bd = NULL;
    while (hl < 4095) {
        ssize_t n = read(fd, h + hl, 4095 - hl);
        if (n <= 0) break;
        hl += (int)n;
        h[hl] = 0;
        if ((bd = strstr(h, "\r\n\r\n"))) break;
    }
    if (!bd) { close(fd); return; }
    char m[16] = "", u[512] = "";
    sscanf(h, "%15s %511s", m, u);
    NSString *p = @(u);

    if ([p isEqualToString:@"/"]) {
        sendRes(fd, 200, "text/html", [NSData dataWithBytes:kWebHTML length:strlen(kWebHTML)]);
        close(fd); return;
    }
    if ([p isEqualToString:@"/api/status"]) { sendRes(fd, 200, "application/json", apiStatus()); close(fd); return; }
    if ([p isEqualToString:@"/api/apps"]) { sendRes(fd, 200, "application/json", apiApps()); close(fd); return; }
    if ([p isEqualToString:@"/api/logs"]) { sendRes(fd, 200, "text/plain;charset=utf-8", apiLogs()); close(fd); return; }
    if ([p hasPrefix:@"/api/launch"]) {
        NSString *bid = qval(p);
        ((BOOL(*)(id, SEL, id))objc_msgSend)(lsWorkspace(), NSSelectorFromString(@"openApplicationWithBundleID:"), bid);
        sendRes(fd, 200, "text/plain", [@"OK" dataUsingEncoding:NSUTF8StringEncoding]);
        close(fd); return;
    }
    if ([p hasPrefix:@"/api/uninstall"]) {
        NSString *d = qval(p);
        if (d.length && ![d containsString:@"/"] && ![d containsString:@".."] && [d hasSuffix:@".app"]) {
            uninstallAppAtPath([kAppsDir stringByAppendingPathComponent:d]);
            wlog([NSString stringWithFormat:@"Removed %@\n", d]);
        }
        sendRes(fd, 200, "text/plain", [@"OK" dataUsingEncoding:NSUTF8StringEncoding]);
        close(fd); return;
    }
    if (!strcmp(m, "POST") && [p hasPrefix:@"/api/install"]) {
        char *cl = strcasestr(h, "Content-Length:");
        long long need = cl ? atoll(cl + 15) : 0;
        const char *tmp = "/private/var/tmp/web-upload.ipa";
        int of = open(tmp, O_WRONLY | O_CREAT | O_TRUNC, 0644);
        bd += 4;
        long long got = hl - (bd - h);
        if (of >= 0 && got > 0) write(of, bd, (size_t)got);
        char *buf = malloc(65536);
        while (of >= 0 && buf && got < need) {
            ssize_t n = read(fd, buf, 65536);
            if (n <= 0) break;
            write(of, buf, (size_t)n);
            got += n;
        }
        if (buf) free(buf);
        if (of >= 0) close(of);
        wlog([NSString stringWithFormat:@"\n[Wi-Fi] Received %lld bytes, installing...\n", got]);
        NSMutableString *l = [NSMutableString string];
        NSString *bid = installIPA([NSURL fileURLWithPath:@(tmp)], l);
        wlog(l);
        sendRes(fd, 200, "text/plain", [(bid ? [@"Installed: " stringByAppendingString:bid] : l) dataUsingEncoding:NSUTF8StringEncoding]);
        close(fd); return;
    }
    sendRes(fd, 404, "text/plain", [@"404" dataUsingEncoding:NSUTF8StringEncoding]);
    close(fd);
}

static int openListenSocket(void) {
    int s = socket(AF_INET, SOCK_STREAM, 0), one = 1;
    if (s < 0) {
        NSString *msg = [NSString stringWithFormat:@"socket() failed: %s\n", strerror(errno)];
        wlog(msg);
        FILE *cf = fopen("/dev/console", "w"); if (cf) { fprintf(cf, "LAVENDER_IPA_WEB %s", msg.UTF8String); fclose(cf); }
        return -1;
    }
    setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in a = {0};
    a.sin_family = AF_INET;
    a.sin_port = htons(8080);
    a.sin_addr.s_addr = INADDR_ANY;
    if (bind(s, (struct sockaddr *)&a, sizeof(a)) != 0 || listen(s, 8) != 0) {
        NSString *msg = [NSString stringWithFormat:@"bind/listen :8080 failed: %s\n", strerror(errno)];
        wlog(msg);
        FILE *cf = fopen("/dev/console", "w"); if (cf) { fprintf(cf, "LAVENDER_IPA_WEB %s", msg.UTF8String); fclose(cf); }
        close(s);
        return -1;
    }
    NSString *msg = [NSString stringWithFormat:@"Web UI listening: http://%@:8080\n", wifiIP()];
    wlog(msg);
    FILE *cf = fopen("/dev/console", "w"); if (cf) { fprintf(cf, "LAVENDER_IPA_WEB %s", msg.UTF8String); fclose(cf); }
    return s;
}

static void startWebServer(void) {
    if (!gWebLog) gWebLog = [NSMutableString string];
    static BOOL started = NO;
    if (started) return;
    started = YES;
    dispatch_async(dispatch_get_global_queue(0, 0), ^{
        int s = -1;
        for (;;) {
            if (s < 0) {
                s = openListenSocket();
                if (s < 0) { usleep(1000000); continue; }
            }
            int c = accept(s, NULL, NULL);
            if (c >= 0) {
                dispatch_async(dispatch_get_global_queue(0, 0), ^{
                    markPcConnected();
                    handleClient(c);
                });
                continue;
            }
            int err = errno;
            if (err == EINTR) continue;
            NSString *msg = [NSString stringWithFormat:@"accept() err %d (%s), reopening socket\n", err, strerror(err)];
            wlog(msg);
            FILE *cf = fopen("/dev/console", "w"); if (cf) { fprintf(cf, "LAVENDER_IPA_WEB %s", msg.UTF8String); fclose(cf); }
            close(s);
            s = -1;
            usleep(500000);
        }
    });
}

static UIButton *mkBtn(NSString *t, UIColor *bg, id tgt, SEL act) {
    UIButton *b = [UIButton buttonWithType:UIButtonTypeSystem];
    [b setTitle:t forState:UIControlStateNormal];
    b.titleLabel.font = [UIFont boldSystemFontOfSize:14];
    b.backgroundColor = bg;
    [b setTitleColor:UIColor.whiteColor forState:UIControlStateNormal];
    b.layer.cornerRadius = 12;
    [b.heightAnchor constraintEqualToConstant:44].active = YES;
    [b addTarget:tgt action:act forControlEvents:UIControlEventTouchUpInside];
    return b;
}

@interface VC : UIViewController
@property (nonatomic, strong) UITextView *tv;
@property (nonatomic, strong) NSString *lastBid;
@end

@implementation VC
- (void)viewDidLoad {
    [super viewDidLoad];
    self.view.backgroundColor = LV_RGB(10, 10, 14);
    UIApplication.sharedApplication.idleTimerDisabled = YES;
    NSString *url = [NSString stringWithFormat:@"http://%@:8080", wifiIP()];

    UIStackView *st = [UIStackView new];
    st.axis = UILayoutConstraintAxisVertical;
    st.spacing = 10;
    st.translatesAutoresizingMaskIntoConstraints = NO;
    [self.view addSubview:st];
    UILayoutGuide *g = self.view.safeAreaLayoutGuide;
    [NSLayoutConstraint activateConstraints:@[
        [st.topAnchor constraintEqualToAnchor:g.topAnchor constant:8],
        [st.bottomAnchor constraintEqualToAnchor:g.bottomAnchor constant:-10],
        [st.leadingAnchor constraintEqualToAnchor:self.view.leadingAnchor constant:14],
        [st.trailingAnchor constraintEqualToAnchor:self.view.trailingAnchor constant:-14],
    ]];

    UILabel *hd = [UILabel new];
    hd.text = @"LavenderIPA   LIVE :8080";
    hd.textColor = UIColor.whiteColor;
    hd.font = [UIFont monospacedSystemFontOfSize:18 weight:UIFontWeightBold];
    [st addArrangedSubview:hd];

    UIView *card = [UIView new];
    card.backgroundColor = LV_RGB(22, 22, 28);
    card.layer.cornerRadius = 14;
    UIStackView *cs = [UIStackView new];
    cs.axis = UILayoutConstraintAxisVertical;
    cs.spacing = 6;
    cs.translatesAutoresizingMaskIntoConstraints = NO;
    [card addSubview:cs];
    [NSLayoutConstraint activateConstraints:@[
        [cs.topAnchor constraintEqualToAnchor:card.topAnchor constant:12],
        [cs.bottomAnchor constraintEqualToAnchor:card.bottomAnchor constant:-12],
        [cs.leadingAnchor constraintEqualToAnchor:card.leadingAnchor constant:14],
        [cs.trailingAnchor constraintEqualToAnchor:card.trailingAnchor constant:-14],
    ]];
    gPcBadge = [UILabel new];
    gPcBadge.text = @"Waiting for PC (keep screen awake)";
    gPcBadge.textColor = LV_RGB(255, 214, 10);
    gPcBadge.font = [UIFont boldSystemFontOfSize:12];
    UILabel *ul = [UILabel new];
    ul.text = url;
    ul.textColor = LV_RGB(100, 210, 255);
    ul.font = [UIFont monospacedSystemFontOfSize:15 weight:UIFontWeightBold];
    UILabel *sb = [UILabel new];
    sb.text = @"Open URL on PC (same Wi-Fi) and drag-drop an .ipa";
    sb.textColor = LV_RGB(160, 165, 175);
    sb.font = [UIFont systemFontOfSize:11];
    [cs addArrangedSubview:gPcBadge];
    [cs addArrangedSubview:ul];
    [cs addArrangedSubview:sb];
    [cs addArrangedSubview:mkBtn(@"Copy URL", LV_RGB(36, 38, 48), self, @selector(copyURL))];
    [st addArrangedSubview:card];

    [st addArrangedSubview:mkBtn(@"Install .ipa from Files / URL", LV_RGB(10, 132, 255), self, @selector(pickIPA))];
    UIStackView *row = [[UIStackView alloc] initWithArrangedSubviews:@[
        mkBtn(@"Installed Apps", LV_RGB(34, 36, 46), self, @selector(showApps)),
        mkBtn(@"Launch Last", LV_RGB(36, 150, 72), self, @selector(launchLast)),
    ]];
    row.distribution = UIStackViewDistributionFillEqually;
    row.spacing = 8;
    [st addArrangedSubview:row];

    self.tv = [UITextView new];
    self.tv.editable = NO;
    self.tv.backgroundColor = LV_RGB(16, 16, 22);
    self.tv.layer.cornerRadius = 12;
    self.tv.textColor = LV_RGB(210, 220, 230);
    self.tv.font = [UIFont monospacedSystemFontOfSize:11.5 weight:UIFontWeightRegular];
    self.tv.textContainerInset = UIEdgeInsetsMake(10, 10, 10, 10);
    self.tv.text = [NSString stringWithFormat:@"Web UI: %@\n", url];
    [st addArrangedSubview:self.tv];

    gOnLog = ^(NSString *m) { self.tv.text = [self.tv.text stringByAppendingString:m]; };
    startWebServer();
}

- (void)copyURL { UIPasteboard.generalPasteboard.string = [NSString stringWithFormat:@"http://%@:8080", wifiIP()]; }

- (void)pickIPA {
    NSMutableArray<NSURL *> *found = [NSMutableArray array];
    NSFileManager *fm = NSFileManager.defaultManager;
    NSMutableArray *dirs = [NSMutableArray arrayWithArray:@[
        @"/private/var/mobile/Downloads",
        @"/private/var/mobile/Documents",
        @"/private/var/mobile/Media/Downloads",
        @"/private/var/tmp",
    ]];
    for (NSString *base in @[@"/private/var/mobile/Containers/Shared/AppGroup", @"/private/var/mobile/Containers/Data/Application"]) {
        for (NSString *g in [fm contentsOfDirectoryAtPath:base error:nil]) {
            NSString *b = [base stringByAppendingPathComponent:g];
            for (NSString *sub in @[@"File Provider Storage", @"File Provider Storage/Downloads", @"Documents", @"Documents/Downloads"]) {
                [dirs addObject:[b stringByAppendingPathComponent:sub]];
            }
        }
    }
    for (NSString *d in dirs) {
        for (NSString *f in [fm contentsOfDirectoryAtPath:d error:nil]) {
            if ([f.pathExtension.lowercaseString isEqualToString:@"ipa"]) {
                [found addObject:[NSURL fileURLWithPath:[d stringByAppendingPathComponent:f]]];
            }
        }
    }
    UIAlertController *ac = [UIAlertController alertControllerWithTitle:@"Select .ipa"
                                                                message:[NSString stringWithFormat:@"Found %lu .ipa(s)", (unsigned long)found.count]
                                                         preferredStyle:UIAlertControllerStyleActionSheet];
    for (NSURL *u in found) {
        [ac addAction:[UIAlertAction actionWithTitle:u.lastPathComponent style:UIAlertActionStyleDefault handler:^(UIAlertAction *a) {
            [self installFromURL:u];
        }]];
    }
    [ac addAction:[UIAlertAction actionWithTitle:@"Download from URL..." style:UIAlertActionStyleDefault handler:^(UIAlertAction *a) {
        UIAlertController *ua = [UIAlertController alertControllerWithTitle:@"IPA URL" message:nil preferredStyle:UIAlertControllerStyleAlert];
        [ua addTextFieldWithConfigurationHandler:^(UITextField *tf) { tf.placeholder = @"https://.../app.ipa"; }];
        [ua addAction:[UIAlertAction actionWithTitle:@"Install" style:UIAlertActionStyleDefault handler:^(UIAlertAction *x) {
            NSURL *u = [NSURL URLWithString:ua.textFields.firstObject.text];
            if (!u) return;
            wlog([NSString stringWithFormat:@"\nDownloading %@...\n", u.lastPathComponent]);
            [[NSURLSession.sharedSession downloadTaskWithURL:u completionHandler:^(NSURL *loc, NSURLResponse *r, NSError *e) {
                if (!loc) {
                    wlog([NSString stringWithFormat:@"DL error: %@\n", e.localizedDescription]);
                    return;
                }
                NSURL *dst = [NSURL fileURLWithPath:@"/private/var/tmp/dl.ipa"];
                [fm removeItemAtURL:dst error:nil];
                [fm copyItemAtURL:loc toURL:dst error:nil];
                [self installFromURL:dst];
            }] resume];
        }]];
        [ua addAction:[UIAlertAction actionWithTitle:@"Cancel" style:UIAlertActionStyleCancel handler:nil]];
        [self presentViewController:ua animated:YES completion:nil];
    }]];
    [ac addAction:[UIAlertAction actionWithTitle:@"Cancel" style:UIAlertActionStyleCancel handler:nil]];
    [self presentViewController:ac animated:YES completion:nil];
}

- (void)installFromURL:(NSURL *)u {
    wlog([NSString stringWithFormat:@"\nInstalling %@...\n", u.lastPathComponent]);
    dispatch_async(dispatch_get_global_queue(0, 0), ^{
        NSMutableString *l = [NSMutableString string];
        NSString *bid = installIPA(u, l);
        dispatch_async(dispatch_get_main_queue(), ^{ if (bid) self.lastBid = bid; });
        wlog(l);
    });
}

- (void)showApps {
    NSFileManager *fm = NSFileManager.defaultManager;
    UIAlertController *ac = [UIAlertController alertControllerWithTitle:@"Installed Apps" message:@"Open or remove" preferredStyle:UIAlertControllerStyleActionSheet];
    for (NSString *f in [fm contentsOfDirectoryAtPath:kAppsDir error:nil]) {
        if (![f hasSuffix:@".app"]) continue;
        NSString *p = [kAppsDir stringByAppendingPathComponent:f];
        NSDictionary *pl = [NSDictionary dictionaryWithContentsOfFile:[p stringByAppendingPathComponent:@"Info.plist"]];
        NSString *bid = pl[@"CFBundleIdentifier"] ?: @"";
        NSString *nm = pl[@"CFBundleDisplayName"] ?: pl[@"CFBundleName"] ?: f;
        [ac addAction:[UIAlertAction actionWithTitle:[NSString stringWithFormat:@"%@ (%@)", nm, bid] style:UIAlertActionStyleDefault handler:^(UIAlertAction *a) {
            UIAlertController *m = [UIAlertController alertControllerWithTitle:nm message:bid preferredStyle:UIAlertControllerStyleActionSheet];
            [m addAction:[UIAlertAction actionWithTitle:@"Open" style:UIAlertActionStyleDefault handler:^(UIAlertAction *x) {
                ((BOOL(*)(id, SEL, id))objc_msgSend)(lsWorkspace(), NSSelectorFromString(@"openApplicationWithBundleID:"), bid);
            }]];
            [m addAction:[UIAlertAction actionWithTitle:@"Remove" style:UIAlertActionStyleDestructive handler:^(UIAlertAction *x) {
                uninstallAppAtPath(p);
                wlog([NSString stringWithFormat:@"Removed %@\n", f]);
            }]];
            [m addAction:[UIAlertAction actionWithTitle:@"Cancel" style:UIAlertActionStyleCancel handler:nil]];
            [self presentViewController:m animated:YES completion:nil];
        }]];
    }
    [ac addAction:[UIAlertAction actionWithTitle:@"Close" style:UIAlertActionStyleCancel handler:nil]];
    [self presentViewController:ac animated:YES completion:nil];
}

- (void)launchLast {
    if (!self.lastBid) return;
    ((BOOL(*)(id, SEL, id))objc_msgSend)(lsWorkspace(), NSSelectorFromString(@"openApplicationWithBundleID:"), self.lastBid);
}
@end

@interface AppD : UIResponder <UIApplicationDelegate>
@property (nonatomic, strong) UIWindow *window;
@end

@implementation AppD
- (BOOL)application:(UIApplication *)a didFinishLaunchingWithOptions:(NSDictionary *)o {
    self.window = [[UIWindow alloc] initWithFrame:UIScreen.mainScreen.bounds];
    self.window.overrideUserInterfaceStyle = UIUserInterfaceStyleDark;
    self.window.rootViewController = [VC new];
    a.idleTimerDisabled = YES;
    [self.window makeKeyAndVisible];
    return YES;
}
@end

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc > 1 && !strcmp(argv[1], "--register")) {
            BOOL ok = registerApp(@"/Applications/LavenderIPA.app", @"System");
            FILE *f = fopen("/dev/console", "w");
            if (f) { fprintf(f, "LAVENDER_IPA_REG ok=%d\n", ok); fclose(f); }
            if (ok) [@"1" writeToFile:@"/private/var/db/.lavender-ipa-reg" atomically:YES encoding:NSUTF8StringEncoding error:nil];
            return ok ? 0 : 1;
        }
        return UIApplicationMain(argc, argv, nil, @"AppD");
    }
}
