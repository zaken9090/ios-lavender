"""lavender: the audio thread sleeps when audio is idle (patch 1281, AUDIO-PLAN A13, PLAN-DRIVERS idle goal).

The TopazAudio thread polled GLINK / APR / the stream / the mics / the jack every 2 ms for ever, and with no
test boot-arg given it parsed audio_step, lv_mic and lv_ear from the command line on every pass. Now:
- the boot tests look at their boot-arg once (when the APR core is up);
- with nothing to do (no speaker / codec stream, no capture, no GLINK traffic for 1 s) the thread waits up to
  lv_audio_idle_ms (default 100; 2 = the old 2 ms polling) and iOS's start (lv_snd_running, lv_mic_running,
  lv_cdc_route) wakes it at once. The jack poller (200 ms unplugged) and the APR answers (apr_call polls GLINK
  itself) are not slowed down by it.

usage: python mk_audioidle.py XNU_TREE   (after mk_jackhal.py)
"""
import sys

tree = sys.argv[1]
pa = f'{tree}/iokit/Kernel/arm/TopazAudio.cpp'
s = open(pa, newline='').read()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static volatile int snd_mode, cdc_route;''', '''static volatile int snd_mode, cdc_route;
/* mk_audioidle.py: the idle audio thread waits on this; iOS's starts wake it */
static int aud_wake;
#define AUD_KICK() thread_wakeup((event_t)&aud_wake)''')
sub('''lv_snd_running(bool on)
{
	snd_want = on;
}''', '''lv_snd_running(bool on)
{
	snd_want = on;
	AUD_KICK();
}''')
sub('''lv_mic_running(bool on)
{
	mic_want = on;
}''', '''lv_mic_running(bool on)
{
	mic_want = on;
	AUD_KICK();
}''')
sub('''	cdc_route = mode == 2 || mode == 3 ? (int)mode : 0;
}''', '''	cdc_route = mode == 2 || mode == 3 ? (int)mode : 0;
	AUD_KICK();
}''')

# the boot tests: one look at the boot-arg
sub('''			    PE_parse_boot_argn("audio_step", &step, sizeof(step)) && step >= 1) {''',
    '''			    (a4a_done = true, PE_parse_boot_argn("audio_step", &step, sizeof(step))) && step >= 1) {''')
sub('''			    PE_parse_boot_argn("lv_mic", &lv_mic, sizeof(lv_mic)) && lv_mic != 0) {''',
    '''			    (mic_done = true, PE_parse_boot_argn("lv_mic", &lv_mic, sizeof(lv_mic))) && lv_mic != 0) {''')
sub('''			    PE_parse_boot_argn("lv_ear", &lv_ear, sizeof(lv_ear)) && lv_ear != 0) {''',
    '''			    (ear_done = true, PE_parse_boot_argn("lv_ear", &lv_ear, sizeof(lv_ear))) && lv_ear != 0) {''')

# the sleep at the end of a pass
sub('''		if (busy) {
			IODelay(200);
		} else if (stream_ready && !playing) {
			assert_wait_timeout((event_t)&stream_wake_flag, THREAD_UNINT, 20, 1000 * NSEC_PER_USEC);
			thread_block(THREAD_CONTINUE_NULL);
		} else {
			IOSleep(2);
		}''', '''		static uint32_t idle_ms = ~0u, busy_at;
		if (idle_ms == ~0u) {
			idle_ms = 100;
			(void)PE_parse_boot_argn("lv_audio_idle_ms", &idle_ms, sizeof(idle_ms));
			idle_ms = idle_ms < 2 ? 2 : idle_ms > 1000 ? 1000 : idle_ms;
			LOG("idle audio thread waits up to %u ms (lv_audio_idle_ms)", idle_ms);
		}
		if (busy) {
			busy_at = ms();
			IODelay(200);
		} else if (stream_ready && !playing) {
			assert_wait_timeout((event_t)&stream_wake_flag, THREAD_UNINT, 20, 1000 * NSEC_PER_USEC);
			thread_block(THREAD_CONTINUE_NULL);
		} else if (idle_ms > 2 && apr_core_state == 1 && !snd_on && !snd_want && cdc_route == 0 && !mic_want && !mic_live &&
		    !a4_playing && ms() - busy_at >= 1000) {
			/* mk_audioidle.py: nothing to stream or record - wait for iOS (AUD_KICK) or the next poll */
			assert_wait_timeout((event_t)&aud_wake, THREAD_UNINT, idle_ms, 1000 * NSEC_PER_USEC);
			thread_block(THREAD_CONTINUE_NULL);
		} else {
			IOSleep(2);
		}''')
open(pa, 'w', newline='\n').write(s)
print('ok')
