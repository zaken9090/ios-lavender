"""lavender: Sandbox "container path" fails (ENOENT) for a process that has no container.

webbookmarksd died about 9 minutes after every boot and again at each relaunch (NSInvalidArgumentException,
-[NSURL initFileURLWithPath:isDirectory:]: nil string parameter, in its "password icons cleanup" activity; run wb1).
SafariCore's -[NSFileManager _safari_getMobileSafariContainerDirectoryURL:isContainerized:] asks
sandbox_container_path_for_pid(getpid()): success = "I am in Safari's container, the buffer is its path"; failure =
ask LaunchServices for the data container of com.apple.mobilesafari. Our answer for a daemon (no CFFIXED_USER_HOME)
was success with an empty string (1039): the path became nil. The buffer is still emptied first (1039: syncdefaultsd
takes it as a path when its first byte is not zero).

usage: python mk_nocontainer2.py XNU_TREE
"""
import sys

path = f'{sys.argv[1]}/bsd/kern/topaz_sandbox_container.c'
s = open(path, newline='').read()
old = '''	end = (const char *)(strings + strings_size);
'''
assert s.count(old) == 1
s = s.replace(old, '''	error = ENOENT;                 /* (mk_nocontainer2.py) no CFFIXED_USER_HOME: not in a container */
''' + old)
open(path, 'w', newline='\n').write(s)
print('ok')
