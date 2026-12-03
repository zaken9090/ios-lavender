"""lavender: Skywalk privileges by entitlement. priv_check_cred asks the MAC policies for a non-root process; on iOS
the Sandbox/AMFI kexts grant PRIV_SKYWALK_* to processes that hold com.apple.private.skywalk.*. Our stand-in policy
refused them all, so bluetoothd (user mobile) could not register the user-pipe nexus its A2DP audio goes through
("nxprov_create: 1", then "Failed to alloc a nexus provider" and a crash in os_channel_get_fd(NULL)): a headset
connected and dropped. Now the entitlement of the calling process decides, as on iOS.

usage: python mk_skpriv.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/bsd/kern/sweet_amfi.c'
s = open(p, newline='').read()
old = '''	if (priv == PRIV_WORK_INTERVAL) {
		return 0;
	}
	char name[20];
'''
assert s.count(old) == 1
s = s.replace(old, '''	if (priv == PRIV_WORK_INTERVAL) {
		return 0;
	}
	/* lavender (mk_skpriv.py): Skywalk's privileges belong to the holders of its entitlements */
	static const struct {
		int priv;
		const char *entitlement;
	} sk[] = {
		{ PRIV_SKYWALK_REGISTER_USER_PIPE, "com.apple.private.skywalk.register-user-pipe" },
		{ PRIV_SKYWALK_REGISTER_KERNEL_PIPE, "com.apple.private.skywalk.register-kernel-pipe" },
		{ PRIV_SKYWALK_REGISTER_NET_IF, "com.apple.private.skywalk.register-net-if" },
		{ PRIV_SKYWALK_REGISTER_FLOW_SWITCH, "com.apple.private.skywalk.register-flow-switch" },
		{ PRIV_SKYWALK_LOW_LATENCY_CHANNEL, "com.apple.private.skywalk.low-latency-channel" },
		{ PRIV_SKYWALK_OBSERVE_ALL, "com.apple.private.skywalk.observe-all" },
		{ PRIV_SKYWALK_OBSERVE_STATS, "com.apple.private.skywalk.observe-stats" },
	};
	for (unsigned i = 0; i < sizeof(sk) / sizeof(sk[0]); i++) {
		if (priv == sk[i].priv) {
			const void *ent = sweet_proc_entitlements(current_proc());
			if (ent != NULL && sweet_entitlements_bool(ent, sk[i].entitlement)) {
				return 0;
			}
			break;
		}
	}
	char name[20];
''')
open(p, 'w', newline='\n').write(s)
print('ok')
