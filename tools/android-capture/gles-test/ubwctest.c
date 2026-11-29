/*
 * ubwctest - headless GLES 3 workload for capturing how the Adreno blob
 * programs UBWC (flag buffers) on a5xx.  Run under libwrap (LD_PRELOAD).
 *
 * Per frame:
 *   pass 1  FBO A (RGBA8 texture, W/div x H/div): clear, opaque quads
 *           (blend off), translucent quads (SRC_ALPHA, ONE_MINUS_SRC_ALPHA),
 *           optional depth/stencil renderbuffer (-z 1)
 *   pass 2  FBO B (same size): 9-tap blur sampling texture A
 *   pass 3  default surface (EGL pbuffer W x H): sample B (upscale if div>1)
 *           + one translucent quad on top, eglSwapBuffers
 * End: glReadPixels from B and from the pbuffer, glFinish.
 *
 * When libwrap is preloaded, a text section (RD_CMD) is written into the .rd
 * file before each pass, so cffdump output shows "cmd: f3 pass2 fboB ...".
 *
 * Build: NDK clang, -lEGL -lGLESv3 (see ../build.sh).  No Java.
 */
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <dlfcn.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#ifndef EGL_OPENGL_ES3_BIT_KHR
#define EGL_OPENGL_ES3_BIT_KHR 0x40
#endif

#define RD_CMD 2 /* enum rd_sect_type in libwrap redump.h; cffdump prints "cmd: ..." */

static void (*rd_section)(int type, const void *buf, int sz);

static void mark(const char *fmt, ...)
{
	char b[256];
	va_list ap;
	va_start(ap, fmt);
	vsnprintf(b, sizeof(b), fmt, ap);
	va_end(ap);
	printf("[ubwctest] %s\n", b);
	fflush(stdout);
	if (rd_section)
		rd_section(RD_CMD, b, (int)strlen(b));
}

static void die(const char *what)
{
	fprintf(stderr, "[ubwctest] FATAL: %s (egl 0x%x, gl 0x%x)\n", what,
		eglGetError(), glGetError());
	exit(1);
}

static void glcheck(const char *where)
{
	GLenum e = glGetError();
	if (e != GL_NO_ERROR) {
		fprintf(stderr, "[ubwctest] GL error 0x%x at %s\n", e, where);
		exit(2);
	}
}

static const char *vs_src =
	"#version 300 es\n"
	"layout(location = 0) in vec2 pos;\n"
	"uniform vec4 rect;\n" /* x0 y0 x1 y1 in NDC */
	"uniform float depth;\n"
	"out vec2 uv;\n"
	"void main() {\n"
	"  uv = pos;\n"
	"  gl_Position = vec4(mix(rect.xy, rect.zw, pos), depth, 1.0);\n"
	"}\n";

static const char *fs_solid_src =
	"#version 300 es\n"
	"precision mediump float;\n"
	"uniform vec4 color;\n"
	"in vec2 uv;\n"
	"out vec4 o;\n"
	"void main() { o = color * (0.75 + 0.25 * uv.x); }\n";

static const char *fs_blur_src =
	"#version 300 es\n"
	"precision mediump float;\n"
	"uniform sampler2D tex;\n"
	"uniform vec2 texel;\n" /* 1/size */
	"in vec2 uv;\n"
	"out vec4 o;\n"
	"void main() {\n"
	"  vec4 s = vec4(0.0);\n"
	"  vec2 d = texel * 1.5;\n"
	"  s += texture(tex, uv + vec2(-d.x, -d.y)) * 1.0;\n"
	"  s += texture(tex, uv + vec2( 0.0, -d.y)) * 2.0;\n"
	"  s += texture(tex, uv + vec2( d.x, -d.y)) * 1.0;\n"
	"  s += texture(tex, uv + vec2(-d.x,  0.0)) * 2.0;\n"
	"  s += texture(tex, uv)                    * 4.0;\n"
	"  s += texture(tex, uv + vec2( d.x,  0.0)) * 2.0;\n"
	"  s += texture(tex, uv + vec2(-d.x,  d.y)) * 1.0;\n"
	"  s += texture(tex, uv + vec2( 0.0,  d.y)) * 2.0;\n"
	"  s += texture(tex, uv + vec2( d.x,  d.y)) * 1.0;\n"
	"  o = s / 16.0;\n"
	"}\n";

static const char *fs_copy_src =
	"#version 300 es\n"
	"precision mediump float;\n"
	"uniform sampler2D tex;\n"
	"in vec2 uv;\n"
	"out vec4 o;\n"
	"void main() { o = texture(tex, uv); }\n";

static GLuint shader(GLenum type, const char *src)
{
	GLuint s = glCreateShader(type);
	GLint ok = 0;
	glShaderSource(s, 1, &src, NULL);
	glCompileShader(s);
	glGetShaderiv(s, GL_COMPILE_STATUS, &ok);
	if (!ok) {
		char log[1024];
		glGetShaderInfoLog(s, sizeof(log), NULL, log);
		fprintf(stderr, "[ubwctest] shader: %s\n", log);
		exit(3);
	}
	return s;
}

struct prog {
	GLuint p;
	GLint rect, depth, color, tex, texel;
};

static struct prog program(const char *fs)
{
	struct prog r;
	GLint ok = 0;
	r.p = glCreateProgram();
	glAttachShader(r.p, shader(GL_VERTEX_SHADER, vs_src));
	glAttachShader(r.p, shader(GL_FRAGMENT_SHADER, fs));
	glLinkProgram(r.p);
	glGetProgramiv(r.p, GL_LINK_STATUS, &ok);
	if (!ok)
		die("link");
	r.rect = glGetUniformLocation(r.p, "rect");
	r.depth = glGetUniformLocation(r.p, "depth");
	r.color = glGetUniformLocation(r.p, "color");
	r.tex = glGetUniformLocation(r.p, "tex");
	r.texel = glGetUniformLocation(r.p, "texel");
	return r;
}

static void quad(const struct prog *p, float x0, float y0, float x1, float y1, float z)
{
	glUniform4f(p->rect, x0, y0, x1, y1);
	glUniform1f(p->depth, z);
	glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
}

static GLuint make_tex(int w, int h)
{
	GLuint t;
	glGenTextures(1, &t);
	glBindTexture(GL_TEXTURE_2D, t);
	glTexStorage2D(GL_TEXTURE_2D, 1, GL_RGBA8, w, h);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
	return t;
}

static GLuint make_fbo(GLuint tex, GLuint depth_rb)
{
	GLuint f;
	glGenFramebuffers(1, &f);
	glBindFramebuffer(GL_FRAMEBUFFER, f);
	glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, tex, 0);
	if (depth_rb)
		glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_DEPTH_STENCIL_ATTACHMENT,
					  GL_RENDERBUFFER, depth_rb);
	if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE)
		die("fbo incomplete");
	return f;
}

static double now_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec * 1e3 + ts.tv_nsec / 1e6;
}

static void usage(const char *a0)
{
	printf("usage: %s [-w 1080] [-h 2340] [-d div] [-n frames] [-q quads]\n"
	       "          [-f flush_per_pass 0|1] [-z depth_stencil 0|1] [-r readback 0|1]\n"
	       "  -d 4  renders passes 1+2 at (w/4 x h/4), pass 3 upscales to w x h\n", a0);
	exit(0);
}

int main(int argc, char **argv)
{
	int W = 1080, H = 2340, div = 1, frames = 10, nquads = 6;
	int flush_pass = 1, use_depth = 0, readback = 1;
	int c;

	while ((c = getopt(argc, argv, "w:h:d:n:q:f:z:r:?")) != -1) {
		switch (c) {
		case 'w': W = atoi(optarg); break;
		case 'h': H = atoi(optarg); break;
		case 'd': div = atoi(optarg); break;
		case 'n': frames = atoi(optarg); break;
		case 'q': nquads = atoi(optarg); break;
		case 'f': flush_pass = atoi(optarg); break;
		case 'z': use_depth = atoi(optarg); break;
		case 'r': readback = atoi(optarg); break;
		default: usage(argv[0]);
		}
	}
	if (div < 1)
		div = 1;
	const int tw = W / div, th = H / div;

	rd_section = (void (*)(int, const void *, int))dlsym(RTLD_DEFAULT, "rd_write_section");
	printf("[ubwctest] libwrap %s\n", rd_section ? "present (markers on)" : "not loaded");

	EGLDisplay dpy = eglGetDisplay(EGL_DEFAULT_DISPLAY);
	EGLint maj = 0, min = 0;
	if (dpy == EGL_NO_DISPLAY || !eglInitialize(dpy, &maj, &min))
		die("eglInitialize");
	const EGLint cfg_attr[] = {
		EGL_SURFACE_TYPE, EGL_PBUFFER_BIT,
		EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT_KHR,
		EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8,
		EGL_DEPTH_SIZE, 0, EGL_STENCIL_SIZE, 0,
		EGL_NONE
	};
	EGLConfig cfg;
	EGLint ncfg = 0;
	if (!eglChooseConfig(dpy, cfg_attr, &cfg, 1, &ncfg) || ncfg < 1)
		die("eglChooseConfig");
	const EGLint pb_attr[] = { EGL_WIDTH, W, EGL_HEIGHT, H, EGL_NONE };
	EGLSurface surf = eglCreatePbufferSurface(dpy, cfg, pb_attr);
	if (surf == EGL_NO_SURFACE)
		die("eglCreatePbufferSurface");
	const EGLint ctx_attr[] = { EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE };
	EGLContext ctx = eglCreateContext(dpy, cfg, EGL_NO_CONTEXT, ctx_attr);
	if (ctx == EGL_NO_CONTEXT)
		die("eglCreateContext");
	if (!eglMakeCurrent(dpy, surf, surf, ctx))
		die("eglMakeCurrent");

	printf("[ubwctest] EGL %d.%d  vendor=%s\n", maj, min, eglQueryString(dpy, EGL_VENDOR));
	printf("[ubwctest] GL_VENDOR=%s\n[ubwctest] GL_RENDERER=%s\n[ubwctest] GL_VERSION=%s\n",
	       glGetString(GL_VENDOR), glGetString(GL_RENDERER), glGetString(GL_VERSION));
	{
		/* QCOM extensions only (e.g. framebuffer_foveated, tiled_rendering) */
		const char *ext = (const char *)glGetString(GL_EXTENSIONS);
		char tok[128];
		printf("[ubwctest] QCOM exts:");
		while (ext && *ext) {
			int n = strcspn(ext, " ");
			if (n > 0 && n < (int)sizeof(tok)) {
				memcpy(tok, ext, n);
				tok[n] = 0;
				if (strstr(tok, "QCOM"))
					printf(" %s", tok);
			}
			ext += n;
			while (*ext == ' ')
				ext++;
		}
		printf("\n");
	}
	printf("[ubwctest] config: surface %dx%d, offscreen %dx%d (div %d), frames %d, "
	       "quads %d+%d, flush/pass %d, depth %d\n",
	       W, H, tw, th, div, frames, nquads, nquads, flush_pass, use_depth);

	struct prog solid = program(fs_solid_src);
	struct prog blur = program(fs_blur_src);
	struct prog copy = program(fs_copy_src);

	static const float verts[] = { 0, 0, 1, 0, 0, 1, 1, 1 };
	GLuint vao, vbo;
	glGenVertexArrays(1, &vao);
	glBindVertexArray(vao);
	glGenBuffers(1, &vbo);
	glBindBuffer(GL_ARRAY_BUFFER, vbo);
	glBufferData(GL_ARRAY_BUFFER, sizeof(verts), verts, GL_STATIC_DRAW);
	glEnableVertexAttribArray(0);
	glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 0, 0);

	mark("setup: tex A/B RGBA8 %dx%d%s", tw, th, use_depth ? " + D24S8 rb on A" : "");
	GLuint texA = make_tex(tw, th), texB = make_tex(tw, th), rb = 0;
	if (use_depth) {
		glGenRenderbuffers(1, &rb);
		glBindRenderbuffer(GL_RENDERBUFFER, rb);
		glRenderbufferStorage(GL_RENDERBUFFER, GL_DEPTH24_STENCIL8, tw, th);
	}
	GLuint fboA = make_fbo(texA, rb), fboB = make_fbo(texB, 0);
	glcheck("setup");

	double t0 = now_ms();
	for (int f = 0; f < frames; f++) {
		double tf = now_ms();
		float ph = f * 0.05f;

		/* pass 1: scene into A */
		mark("f%d pass1 fboA %dx%d clear+%d opaque+%d blended", f, tw, th, nquads, nquads);
		glBindFramebuffer(GL_FRAMEBUFFER, fboA);
		glViewport(0, 0, tw, th);
		glClearColor(0.10f, 0.12f, 0.20f, 1.0f);
		if (use_depth) {
			glClearDepthf(1.0f);
			glClearStencil(0);
			glEnable(GL_DEPTH_TEST);
			glDepthFunc(GL_LESS);
			glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT | GL_STENCIL_BUFFER_BIT);
		} else {
			glClear(GL_COLOR_BUFFER_BIT);
		}
		glUseProgram(solid.p);
		glDisable(GL_BLEND);
		for (int i = 0; i < nquads; i++) {
			float x = -0.9f + 0.3f * i + 0.1f * ph, y = -0.8f + 0.25f * i;
			glUniform4f(solid.color, 0.2f + 0.13f * i, 0.8f - 0.1f * i, 0.3f + 0.05f * (f % 4), 1.0f);
			quad(&solid, x, y, x + 0.5f, y + 0.6f, 0.5f - 0.05f * i);
		}
		glEnable(GL_BLEND);
		glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
		if (use_depth)
			glDepthMask(GL_FALSE);
		for (int i = 0; i < nquads; i++) {
			float x = 0.8f - 0.3f * i - 0.1f * ph, y = -0.9f + 0.3f * i;
			glUniform4f(solid.color, 1.0f, 0.5f + 0.08f * i, 0.1f * i, 0.45f);
			quad(&solid, x - 0.6f, y, x, y + 0.5f, 0.2f);
		}
		if (use_depth) {
			glDepthMask(GL_TRUE);
			glDisable(GL_DEPTH_TEST);
		}
		glDisable(GL_BLEND);
		glcheck("pass1");
		if (flush_pass)
			glFlush();

		/* pass 2: 9-tap blur A -> B */
		mark("f%d pass2 fboB %dx%d blur9 sampling texA", f, tw, th);
		glBindFramebuffer(GL_FRAMEBUFFER, fboB);
		glViewport(0, 0, tw, th);
		glUseProgram(blur.p);
		glActiveTexture(GL_TEXTURE0);
		glBindTexture(GL_TEXTURE_2D, texA);
		glUniform1i(blur.tex, 0);
		glUniform2f(blur.texel, 1.0f / tw, 1.0f / th);
		quad(&blur, -1, -1, 1, 1, 0);
		glcheck("pass2");
		if (flush_pass)
			glFlush();

		/* pass 3: B -> default surface (+ translucent overlay) */
		mark("f%d pass3 pbuffer %dx%d sample texB%s + blended overlay", f, W, H,
		     div > 1 ? " (upscale)" : "");
		glBindFramebuffer(GL_FRAMEBUFFER, 0);
		glViewport(0, 0, W, H);
		glUseProgram(copy.p);
		glBindTexture(GL_TEXTURE_2D, texB);
		glUniform1i(copy.tex, 0);
		quad(&copy, -1, -1, 1, 1, 0);
		glUseProgram(solid.p);
		glEnable(GL_BLEND);
		glUniform4f(solid.color, 0.0f, 0.0f, 0.0f, 0.3f);
		quad(&solid, -1.0f, 0.7f, 1.0f, 1.0f, 0);
		glDisable(GL_BLEND);
		glcheck("pass3");
		if (!eglSwapBuffers(dpy, surf))
			die("eglSwapBuffers");
		printf("[ubwctest] frame %d submitted in %.2f ms\n", f, now_ms() - tf);
	}

	if (readback) {
		unsigned char px[4] = { 0 }, px2[4] = { 0 };
		mark("readback: glReadPixels fboB(%d,%d) and pbuffer(%d,%d)", tw / 2, th / 2, W / 2, H / 2);
		glBindFramebuffer(GL_FRAMEBUFFER, fboB);
		glReadPixels(tw / 2, th / 2, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, px);
		glBindFramebuffer(GL_FRAMEBUFFER, 0);
		glReadPixels(W / 2, H / 2, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, px2);
		glcheck("readback");
		printf("[ubwctest] fboB center rgba=%u,%u,%u,%u  pbuffer center rgba=%u,%u,%u,%u\n",
		       px[0], px[1], px[2], px[3], px2[0], px2[1], px2[2], px2[3]);
	}
	mark("glFinish");
	glFinish();
	printf("[ubwctest] done: %d frames in %.1f ms\n", frames, now_ms() - t0);

	eglMakeCurrent(dpy, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
	eglDestroyContext(dpy, ctx);
	eglDestroySurface(dpy, surf);
	eglTerminate(dpy);
	return 0;
}
