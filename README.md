# EasyCall — How I turned an old Logitech speakerphone into a real phone

## It started with a drawer

I found a Logitech EasyCall Speakerphone in a drawer. It's from around 2008 —
back when Skype was big and Logitech made accessories for it. A wireless
conference speakerphone with touch buttons: Answer, Hangup, Volume, Mute.
Nice design, decent sound, and completely useless in 2026 because no software
supports it anymore.

I have a Raspberry Pi 5 running Asterisk PBX for all the home telephony.
Every phone in the house is a SIP softphone — 1001 is the living room,
1002 is my son Alexander, 1003 is my daughter Line, 1004 is me. And I
thought: can this old speakerphone just become a desk phone?

It could. But it took an evening and a fair amount of swearing.

## What I ended up with

The speakerphone now sits on my desk, plugged into the RPi via USB.
When someone calls extension 1007, the blue ring lights up and a ringtone
plays through the speaker. I press the Answer button and the conversation
runs — full duplex, good audio quality, no delay.

**Answer** — picks up the call.
**Hangup** — ends the call.
**Volume up/down** — adjusts the speaker.
**Mute** — mutes the microphone.

No screen. No app. Just a speakerphone that works like a phone.

## What's running under the hood

Three things working together:

```
┌─────────────────────────┐
│  Logitech EasyCall      │
│  Speakerphone + Remote  │
└──────┬──────┬───────────┘
       │USB   │USB
┌──────┴──────┴───────────────────────────┐
│  Raspberry Pi 5                         │
│                                         │
│  ┌─────────────┐  ┌──────────────────┐  │
│  │ easycall.py  │  │ baresip (ext1007)│  │
│  │ HID→AMI/SIP │──│ SIP softphone    │  │
│  └──────┬──────┘  └────────┬─────────┘  │
│         │                  │             │
│  ┌──────┴──────────────────┴──────────┐  │
│  │  Asterisk PBX (PJSIP)             │  │
│  └────────────────────────────────────┘  │
└─────────────────────────────────────────┘
```

**baresip** is the actual SIP phone. It registers as extension 1007 on my
Asterisk and handles mic and speaker directly via ALSA. Headless, no GUI,
uses under 10 MB of RAM. It took a while to get configured — it wouldn't
register, then there was a port conflict with Asterisk, and finally there
was no audio because `direct_media` was set to `yes`. Those mistakes are
documented in [INSTALL.md](INSTALL.md) so you don't have to make them.

**easycall_full.py** is my Python daemon — the glue that ties everything
together. It does two things at once: listens to USB HID data from the
speakerphone's buttons, and maintains a live connection to Asterisk Manager
Interface so it knows when the phone is ringing. Press Answer → it sends
`accept` to baresip. Press Hangup → it hangs up via both baresip and AMI.
Incoming call → it starts a ringtone loop through the speaker.

**Asterisk** is my PBX. It has no idea there's a recycled speakerphone on
the other end. It just sees a SIP endpoint.

## The hard part: finding the buttons

Audio was easy. Linux recognizes EasyCall as a standard USB sound card.
Plug and play. The buttons were a whole different story.

The speakerphone has a wireless RF receiver (046d:c51c) that sends HID
reports over USB. Linux sees it as a keyboard + mouse, but the keypresses
map to nothing useful. I had to reverse-engineer the protocol.

I ran `sudo usbhid-dump -m 046d:c51c -e stream` and pressed every button
while taking notes on the hex output. Turned out to be pretty clean:

| What I pressed | What the USB sent |
|----------------|-------------------|
| Answer | `03 31 10 00 00` |
| Hangup | `03 32 10 00 00` |
| Volume Up | `03 E9 00 00 00` |
| Volume Down | `03 EA 00 00 00` |
| Mute | `03 38 10 00 00` |
| (released button) | `03 00 00 00 00` |

Five bytes. Report ID, Usage ID, a flag byte indicating Telephony or
Consumer usage page, and two null bytes. Elegant, actually.

But then I hit the real trap: `usbhid-dump` claims the USB interface
exclusively via libusb. If the process dies without cleaning up — and it
does, e.g. on systemd restart — the interface gets **locked**. The kernel
HID driver can't bind, a new `usbhid-dump` can't claim it, and `fuser`
shows a zombie process holding on.

The fix was to kill the process, force-unbind the USB device from the `usbfs`
driver, and let the kernel re-enumerate. Three commands, but it took me a
couple of hours to figure out what was wrong. It's all documented in the
install guide now.

## Hardware

| Device | USB ID | What it does |
|--------|--------|-------------|
| EasyCall Speakerphone | `046d:0a06` | Microphone + speaker |
| VoIP USB Dual RF Receiver | `046d:c51c` | Wireless receiver for the buttons |

The speakerphone runs 16/24-bit, up to 48 kHz, with a mixer that has volume,
bass, treble, AGC and bass boost. Surprisingly good audio quality for a device
that's almost 20 years old.

## Repo overview

| File | What it does |
|------|-------------|
| `easycall_full.py` | Main daemon: HID buttons, AMI tracking, baresip control, ringtone |
| `config/baresip/config` | baresip config — ALSA, codecs, ctrl_tcp port |
| `config/baresip/accounts` | SIP account template |
| `config/baresip.service` | systemd unit for baresip |
| `config/easycall.service` | systemd unit for button daemon |
| `config/asound.conf` | ALSA — sets EasyCall as default sound card |
| `config/console.conf` | Asterisk chan_console config |
| `config/90-easycall.rules` | udev rule so card number doesn't change on reboot |

## Want to try it yourself?

[INSTALL.md](INSTALL.md) has the full guide, step by step. Including all the
mistakes I made so you can skip them.

[MODS.md](MODS.md) has ideas for taking it further: button remapping, long-press,
hardware LED hack, DTMF, audio profiles and walkie-talkie mode.

## Danish version

Leder du efter den danske version? Se [easycall](https://github.com/brunoclausen/easycall).

## License

MIT
