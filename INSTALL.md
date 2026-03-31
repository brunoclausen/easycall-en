# Installation and Setup

Complete guide to setting up a Logitech EasyCall Speakerphone as a SIP desk phone
on a Raspberry Pi with Asterisk PBX.

## Prerequisites

- Raspberry Pi (tested on RPi5 with Debian/aarch64)
- Asterisk PBX with PJSIP (tested with certified-22.8-cert1)
- Logitech EasyCall Speakerphone + VoIP USB Dual RF Receiver
- Python 3

### Required packages

```bash
sudo apt install alsa-utils sox evtest usbhid-dump baresip
```

## Step 1: Connect USB devices

Plug in both the speakerphone and the RF receiver. Verify:

```bash
lsusb | grep Logitech
# Bus 003 Device 004: ID 046d:0a06 Logitech, Inc. EasyCall Speakerphone
# Bus 003 Device 003: ID 046d:c51c Logitech, Inc. VoIP USB Dual RF Receiver

aplay -l | grep Speakerphone
# card 2: Speakerphone [EasyCall Speakerphone], device 0: USB Audio [USB Audio]
```

## Step 2: ALSA configuration

Set EasyCall as the default sound card:

```bash
sudo tee /etc/asound.conf << 'EOF'
defaults.pcm.card 2
defaults.ctl.card 2

pcm.!default {
    type plug
    slave.pcm "hw:2,0"
}

ctl.!default {
    type hw
    card 2
}
EOF
```

### udev rule for stable card number

USB devices can change card number on reboot. Fix with udev:

```bash
sudo tee /etc/udev/rules.d/90-easycall.rules << 'EOF'
# Logitech EasyCall Speakerphone - stable ALSA card number
SUBSYSTEM=="sound", ATTR{id}=="Speakerphone", ATTR{number}="2"
# Ensure asterisk user has access
SUBSYSTEM=="sound", ATTR{id}=="Speakerphone", GROUP="audio", MODE="0660"
EOF

sudo udevadm control --reload-rules
```

## Step 3: Mixer settings

Optimal VoIP settings:

```bash
# Speaker volume (70% ~ -10dB, good starting point)
amixer -c 2 sset 'Speaker' 70% on

# Microphone capture (80% ~ 26dB gain)
amixer -c 2 sset 'Mic' 80% cap

# Auto Gain Control - recommended for VoIP
amixer -c 2 sset 'Auto Gain Control' on

# Bass Boost - disable for clearer speech
amixer -c 2 sset 'Bass Boost' off

# Equalizer
amixer -c 2 sset 'Bass' 50%
amixer -c 2 sset 'Treble' 60%
```

### Save mixer settings persistently

```bash
sudo alsactl store 2
```

### Test audio

```bash
# Test speaker (440Hz tone)
speaker-test -c 2 -D hw:2,0 -t sine -f 440 -l 1 -p 2

# Record and play back (microphone test)
arecord -D hw:2,0 -f S16_LE -r 16000 -c 1 -d 3 /tmp/test.wav
aplay -D hw:2,0 /tmp/test.wav

# Test via Asterisk
sudo /usr/sbin/asterisk -rx "channel originate Console/easycall application Playback tt-monkeys"
```

## Step 4: Asterisk chan_console

Configure Asterisk to use EasyCall as a console channel:

```bash
sudo tee /etc/asterisk/console.conf << 'EOF'
[general]
autoanswer = yes
context = from-internal
extension = s

[easycall]
input_device = default
output_device = default
autoanswer = yes
context = from-internal
extension = s
callerid = EasyCall <1007>
language = en
active = yes
EOF

# Reload
sudo /usr/sbin/asterisk -rx "module reload chan_console.so"

# Verify
sudo /usr/sbin/asterisk -rx "console list available"
# Should show: EasyCall Speakerphone: USB Audio (hw:2,0)

sudo /usr/sbin/asterisk -rx "console list devices"
# Should show: easycall with Input/Output: default
```

**Important:** The asterisk user must be in the `audio` group:

```bash
sudo usermod -aG audio asterisk
```

## Step 5: baresip — headless SIP client

baresip is the SIP softphone that registers as extension 1007 on Asterisk
and handles the actual audio (microphone + speaker) via ALSA. The EasyCall
buttons control baresip via the `ctrl_tcp` module.

### Why baresip?

- Headless — runs as a daemon with no GUI
- ALSA support — uses EasyCall directly via `plughw:2,0`
- ctrl_tcp — remote control via TCP socket (JSON netstring protocol)
- Lightweight — uses <10MB RAM on RPi

### Install baresip

```bash
sudo apt install baresip
# Installs: baresip-core, baresip-ffmpeg, codecs, etc.
# Version: 1.1.0-3 (Debian Trixie)
```

### PJSIP endpoint in Asterisk

First, create a PJSIP endpoint for baresip. Add to
`/etc/asterisk/pjsip_custom_users.conf` (or whichever file you use for endpoints):

```ini
[1007]
type=endpoint
context=internal
transport=transport-udp
auth=auth1007
aors=1007
callerid="Desk Phone" <1007>
disallow=all
allow=alaw,ulaw,g722,opus
direct_media=no
rtp_symmetric=yes
force_rport=yes
rewrite_contact=yes
deny=0.0.0.0/0.0.0.0
permit=192.168.1.0/24

[auth1007]
type=auth
auth_type=userpass
username=1007
password=YOUR_SECURE_PASSWORD

[1007]
type=aor
max_contacts=5
remove_existing=yes
qualify_frequency=60
```

Reload:

```bash
sudo /usr/sbin/asterisk -rx "pjsip reload"
```

### Configure baresip

Create config directory and files:

```bash
sudo mkdir -p /etc/baresip
```

**`/etc/baresip/accounts`** — SIP account:

```
<sip:1007@192.168.1.2>;auth_pass=YOUR_SECURE_PASSWORD;regint=60;outbound=sip:192.168.1.2:5060;
```

**`/etc/baresip/config`** — main configuration:

```ini
# SIP — use port 5090 to avoid conflict with Asterisk on 5060
sip_listen              0.0.0.0:5090

# Audio — EasyCall Speakerphone (ALSA card 2)
audio_player            alsa,plughw:2,0
audio_source            alsa,plughw:2,0
audio_alert             alsa,plughw:Speakerphone

# Module path
module_path             /usr/lib/baresip/modules

# Modules
module                  alsa.so
module                  g711.so
module                  opus.so
module                  srtp.so
module                  account.so
module                  ctrl_tcp.so
module                  menu.so
module                  aufile.so

# ctrl_tcp — listen on localhost only, port 4444
# The EasyCall daemon uses this to send /accept and /hangup
ctrl_tcp_listen         127.0.0.1:4444

# Ringtone (played via audio_alert device)
ring_tone               /usr/share/baresip/ring.wav
```

**Key configuration choices:**

| Setting | Value | Why |
|---------|-------|-----|
| `sip_listen 0.0.0.0:5090` | Port 5090 | Avoid conflict with Asterisk (5060) |
| `audio_player alsa,plughw:2,0` | Card 2 | EasyCall speakerphone |
| `audio_source alsa,plughw:2,0` | Card 2 | EasyCall microphone |
| `ctrl_tcp_listen 127.0.0.1:4444` | Localhost only | Security — local access only |
| `module alsa.so` | ALSA driver | Direct hardware access, no PulseAudio |
| `module ctrl_tcp.so` | TCP control | Allows easycall.py to control calls |
| `module g711.so` + `opus.so` | Codecs | Standard VoIP codecs |

### Install as systemd service

```bash
sudo tee /etc/systemd/system/baresip.service << 'EOF'
[Unit]
Description=Baresip SIP client (EasyCall 1007)
After=network.target asterisk.service

[Service]
Type=simple
ExecStart=/usr/bin/baresip -f /etc/baresip
Restart=always
RestartSec=3
User=root

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable baresip
sudo systemctl start baresip
```

**Note:** baresip runs as root because it needs access to ALSA devices.
Alternatively, run it as a dedicated user in the `audio` group.

### Verify registration

```bash
# Check that baresip is running
systemctl status baresip

# Check that the endpoint is registered in Asterisk
sudo /usr/sbin/asterisk -rx "pjsip show endpoint 1007"
# Should show: Contact status "Avail"

# Test ctrl_tcp connection
echo '{"command":"reginfo","params":""}' | nc -q1 127.0.0.1 4444
```

### Problems I ran into (and solutions)

#### Problem 1: baresip couldn't open ALSA device

First attempt with `audio_player alsa,default` gave:

```
alsa: could not open default (No such file or directory)
```

**Cause:** baresip ran as root, but `/etc/asound.conf` pointed to card 2 which
wasn't available at boot yet (USB devices initialize late).

**Fix:** Use explicit device name instead of `default`:

```ini
audio_player            alsa,plughw:2,0
audio_source            alsa,plughw:2,0
```

`plughw` (instead of `hw`) provides automatic sample rate conversion, so baresip
doesn't fail if it requests a rate the device doesn't support natively.

#### Problem 2: SIP registration failed

baresip started but never registered with Asterisk:

```
ua: SIP register failed: 401 Unauthorized
```

**Cause:** Password in `/etc/baresip/accounts` didn't match `auth_type=userpass`
in Asterisk's `pjsip_custom_users.conf`. The format in baresip's accounts file
is specific — password is given as a URI parameter:

```
<sip:1007@192.168.1.2>;auth_pass=PASSWORD;regint=60;outbound=sip:192.168.1.2:5060;
```

**Fix:** Make sure `auth_pass` in baresip matches `password` in Asterisk's
`[auth1007]` section. Semicolon-separated parameters, no spaces.

#### Problem 3: Port conflict with Asterisk

baresip's default SIP port is 5060 — same as Asterisk:

```
sip: bind: Address already in use
```

**Fix:** Set baresip to a different port in config:

```ini
sip_listen              0.0.0.0:5090
```

And add `outbound=sip:192.168.1.2:5060` in the accounts file so baresip
registers against Asterisk's actual port.

#### Problem 4: No audio after answer — RTP timeout

Calls were answered but there was no audio in either direction. Asterisk logged:

```
WARNING: Attempt to send RTP to 0.0.0.0 but no destination
```

**Cause:** `direct_media=yes` in the PJSIP endpoint. Asterisk tried to send
RTP directly between endpoints, but baresip and the other phone were both
behind NAT/localhost.

**Fix:** Set `direct_media=no` in the PJSIP endpoint:

```ini
[1007]
type=endpoint
direct_media=no
rtp_symmetric=yes
force_rport=yes
rewrite_contact=yes
```

#### Problem 5: ctrl_tcp not available

easycall.py couldn't connect to baresip:

```
[baresip] Not available (Connection refused)
```

**Cause:** `ctrl_tcp.so` module wasn't loaded. It must be explicitly specified in config:

```ini
module                  ctrl_tcp.so
ctrl_tcp_listen         127.0.0.1:4444
```

**Important:** The `ctrl_tcp_listen` line must come *after* the module lines in config.
Order matters in baresip config.

### How easycall.py communicates with baresip

The `ctrl_tcp` module uses JSON over the **netstring** protocol (length:data,):

```python
import socket, json

def baresip_cmd(cmd):
    s = socket.create_connection(("127.0.0.1", 4444), timeout=1.5)
    payload = json.dumps({"command": cmd, "params": ""}).encode()
    # Netstring format: "length:payload,"
    ns = str(len(payload)).encode() + b":" + payload + b","
    s.sendall(ns)
    resp = s.recv(4096)
    s.close()
    return resp

# Answer call
baresip_cmd("accept")

# Hang up
baresip_cmd("hangup")
```

Commands used by the easycall daemon:

| Command | Action |
|---------|--------|
| `accept` | Answer incoming call |
| `hangup` | End active call |
| `reginfo` | Show registration status |

## Step 6: HID buttons — from zero to working

### The problem

The EasyCall speakerphone's buttons (Answer, Hangup, Vol+/-, Mute) are on the
device itself but communicate wirelessly via the **VoIP USB Dual RF Receiver (046d:c51c)**.
The receiver is a USB HID device — but Linux recognizes it as a standard keyboard/mouse,
and there's no out-of-the-box VoIP button support.

The challenge: figure out what the buttons send, and map them to Asterisk actions.

### Step 6a: Identify the USB HID device

```bash
lsusb | grep Logitech
# Bus 003 Device 003: ID 046d:c51c Logitech, Inc. VoIP USB Dual RF Receiver
# Bus 003 Device 004: ID 046d:0a06 Logitech, Inc. EasyCall Speakerphone

# See which driver binds the interface
cat /sys/bus/usb/devices/3-1.1/3-1.1:1.0/uevent
# DRIVER=usbhid  (or usbfs if something is claiming it)
# INTERFACE=3/1/1  ← HID Boot Interface (keyboard)
# INTERFACE=3/1/2  ← HID Boot Interface (mouse/consumer)
```

The receiver has two HID interfaces:
- Interface 0 (`3/1/1`): Keyboard/Telephony — this is where call buttons come from
- Interface 1 (`3/1/2`): Mouse/Consumer — this is where volume buttons come from

### Step 6b: Read raw HID data

Install `usbhid-dump` (from the `usbutils` package or standalone):

```bash
sudo apt install usbhid-dump
```

Run in stream mode and press the buttons:

```bash
sudo usbhid-dump -m 046d:c51c -e stream
```

**Important:** `usbhid-dump` uses libusb and claims the USB interface exclusively.
This means the kernel HID driver (usbhid) automatically unbinds, and `/dev/hidraw*`
and `/dev/input/event*` disappear while `usbhid-dump` is running.

Press each button and note the output. Each button sends a 5-byte HID report:

```
003:003:001:STREAM             03 31 10 00 00   ← Answer pressed
003:003:001:STREAM             03 00 00 00 00   ← Answer released
003:003:001:STREAM             03 32 10 00 00   ← Hangup pressed
003:003:001:STREAM             03 00 00 00 00   ← Hangup released
003:003:001:STREAM             03 E9 00 00 00   ← Volume Up
003:003:001:STREAM             03 00 00 00 00   ← Release
003:003:001:STREAM             03 EA 00 00 00   ← Volume Down
003:003:001:STREAM             03 00 00 00 00   ← Release
003:003:001:STREAM             03 38 10 00 00   ← Mute
003:003:001:STREAM             03 00 00 00 00   ← Release
```

### Step 6c: Understanding the HID protocol

The report format is:

```
Byte 0: Report ID (always 0x03)
Byte 1: HID Usage ID
Byte 2: Usage Page flag (0x10 = Telephony, 0x00 = Consumer)
Byte 3-4: Always 0x00
```

Complete button mapping:

| HID Data | Usage Page | Usage ID | Button |
|----------|-----------|----------|--------|
| `03 31 10 00 00` | Telephony (0x0B) | Flash Hook (0x31) | Answer/Accept |
| `03 32 10 00 00` | Telephony (0x0B) | Drop (0x32) | Hangup/Reject |
| `03 E9 00 00 00` | Consumer (0x0C) | Volume Increment (0xE9) | Volume Up |
| `03 EA 00 00 00` | Consumer (0x0C) | Volume Decrement (0xEA) | Volume Down |
| `03 38 10 00 00` | Telephony (0x0B) | Phone Mute (0x38) | Mute |
| `03 00 00 00 00` | — | — | Release (button released) |

### Step 6d: Driver conflict — usbhid vs. usbfs

This is the biggest trap. When `usbhid-dump` runs, it claims the USB interface via
libusb (the usbfs driver). This works fine — but it means:

1. The kernel HID driver (usbhid) **unbinds** automatically
2. `/dev/hidraw*` devices **disappear**
3. `/dev/input/event*` for the receiver **disappears**
4. Only the `usbhid-dump` process can read HID data

If `usbhid-dump` crashes or is killed without releasing, the USB interface gets
**locked in the usbfs driver**, and neither the kernel driver nor a new `usbhid-dump`
can access it.

**Diagnosis:**

```bash
# Check what's binding the interface
cat /sys/bus/usb/devices/3-1.1/3-1.1:1.0/uevent | grep DRIVER
# DRIVER=usbfs   ← PROBLEM: libusb has claimed it
# DRIVER=usbhid  ← OK: kernel HID driver

# Find the blocking process
sudo fuser -v /dev/bus/usb/003/003
# root  12345 F.... usbhid-dump   ← this one is holding the interface

# Check for zombie usbhid-dump
ps aux | grep usbhid
```

**Fix — release the interface:**

```bash
# 1. Kill the stuck process
sudo killall -9 usbhid-dump

# 2. Force USB re-enumerate (unbind + rebind the entire device)
sudo bash -c 'echo 3-1.1 > /sys/bus/usb/drivers/usb/unbind'
sleep 2
sudo bash -c 'echo 3-1.1 > /sys/bus/usb/drivers/usb/bind'

# 3. Verify the usbhid driver binds again
cat /sys/bus/usb/devices/3-1.1/3-1.1:1.0/uevent | grep DRIVER
# DRIVER=usbhid
```

### Step 6e: Python daemon — easycall_full.py

The script runs `usbhid-dump` as a subprocess and parses output line by line.
On each button press:

1. Parse hex data from `usbhid-dump` stdout
2. Look up in `BUTTONS` dict to find the action
3. Debounce (200ms) to avoid double-presses
4. Execute the action (baresip command, AMI hangup, amixer volume)

Meanwhile, an **AMI client** runs in a background thread that:
- Maintains a connection to Asterisk Manager Interface (port 5038)
- Tracks active channels for our extension
- Starts ringtone playback on incoming calls (`Newchannel` event with `Ring`/`Ringing` state)
- Stops ringtone when the call is answered (`Up` state) or ended (`Hangup` event)

### Step 6f: Install the daemon

```bash
sudo mkdir -p /opt/easycall
sudo cp easycall_full.py /opt/easycall/
sudo cp .env.example /opt/easycall/.env
# Edit /opt/easycall/.env with your credentials

sudo cp config/easycall.service /etc/systemd/system/

sudo systemctl daemon-reload
sudo systemctl enable easycall
sudo systemctl start easycall

# Check the log
journalctl -u easycall -f
# Or: tail -f /var/log/easycall.log
```

### Step 6g: Configuration

Edit the top of `easycall_full.py`:

```python
BARESIP_HOST   = "127.0.0.1"    # baresip ctrl interface
BARESIP_PORT   = 4444            # baresip ctrl port
AMI_HOST       = "127.0.0.1"    # Asterisk Manager Interface
AMI_PORT       = 5038
AMI_USER       = "admin"         # manager.conf username
AMI_SECRET     = "your-secret"   # manager.conf secret
MY_EXTENSION   = "1007"          # The PJSIP extension baresip uses
```

### Step 6h: Verify it works

```bash
# 1. Check that the service is running
systemctl status easycall

# 2. Watch the log in real time
tail -f /var/log/easycall.log

# 3. Press the Answer button — you should see:
# [2026-03-31 20:12:18] HID 03 31 10 00 00 → ANSWER
# [2026-03-31 20:12:18] ANSWER
# [2026-03-31 20:12:18] [baresip] /accept → ...

# 4. Call extension 1007 from another phone
# You should hear the ringtone in the speakerphone
# Press Answer — the call is answered
# Press Hangup — the call ends
```

## Troubleshooting

### chan_console doesn't see the device

```bash
# Reload the module (unload + load)
sudo /usr/sbin/asterisk -rx "module unload chan_console.so"
sudo /usr/sbin/asterisk -rx "module load chan_console.so"
```

### usbhid-dump fails with "Failed to claim: Resource busy"

Another process is using the USB interface:

```bash
sudo fuser -v /dev/bus/usb/003/003
# Kill the blocking process
sudo kill <pid>
```

### No card 2

```bash
cat /proc/asound/cards
# If Speakerphone isn't there, check USB connection:
dmesg | tail -20
```

### Buttons not responding

1. Check that the service is running: `systemctl status easycall`
2. Check the log: `tail -f /var/log/easycall.log`
3. Test HID manually: `sudo usbhid-dump -m 046d:c51c -e stream`
4. Check that baresip is running and listening on port 4444
