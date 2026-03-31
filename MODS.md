# Mods and Hacks — Logitech EasyCall Speakerphone

Tips, tricks and hacks to get more out of your EasyCall speakerphone.

## Hardware overview

Logitech EasyCall is a **discontinued** product from around 2008-2012, designed for Skype.
It consists of two USB devices:

- **Speakerphone (046d:0a06):** Full-duplex USB Audio Class device with speaker and microphone.
  Supports 6.4-48kHz sample rates, 16/24-bit, stereo playback and mono capture.
- **VoIP USB Dual RF Receiver (046d:c51c):** 2.4GHz wireless HID receiver.
  Receives button presses from the speakerphone's touch panel and sends them as USB HID reports.

Both devices use standard USB classes (Audio + HID), so they work **driverless** on Linux.

## HID Protocol Reverse Engineering

### Raw HID data

The RF receiver sends 5-byte HID reports. Format:

```
Byte 0: Report ID (always 0x03)
Byte 1: Usage ID (button code)
Byte 2: Flags/modifier
Byte 3-4: Always 0x00
```

### Known HID Usage IDs

| Byte 1-2 | USB HID Usage | Action |
|----------|---------------|--------|
| `31 10` | Telephony: Flash Hook | Answer/Accept call |
| `32 10` | Telephony: Drop | Hangup/End call |
| `E9 00` | Consumer: Volume Increment | Volume up |
| `EA 00` | Consumer: Volume Decrement | Volume down |
| `38 10` | Telephony: Phone Mute | Mute microphone |
| `00 00` | (none) | Release / button released |

Flag byte `0x10` indicates Telephony Usage Page (0x0B), while `0x00` is Consumer Usage Page (0x0C).

### Reading HID data

```bash
# Method 1: usbhid-dump (requires root, claims USB interface)
sudo usbhid-dump -m 046d:c51c -e stream

# Method 2: evtest (if the device is bound to the usbhid driver)
sudo evtest /dev/input/eventX

# Method 3: Raw hidraw (if hidraw device exists)
sudo xxd /dev/hidraw0
```

**Note:** `usbhid-dump` uses libusb and claims the USB interface exclusively.
This means the kernel HID driver (usbhid) cannot bind the device simultaneously.
The script `easycall_full.py` starts `usbhid-dump` as a subprocess and keeps it running.

## Mod 1: Customize button actions

Edit `BUTTONS` and `ACTIONS` in `easycall_full.py`:

```python
# Example: ANSWER button starts intercom instead
def do_intercom():
    """Call the kitchen speaker directly"""
    subprocess.run([
        "sudo", "/usr/sbin/asterisk", "-rx",
        "channel originate PJSIP/1001 application Playback beep"
    ])

ACTIONS["ANSWER"] = do_intercom
```

### Button remapping ideas

| Button | Default | Alternative idea |
|--------|---------|-----------------|
| Answer | Answer call | Start intercom / Call specific number |
| Hangup | Hang up | Activate DND (Do Not Disturb) |
| Mute | Mute mic | Toggle speaker + mic (full mute) |
| Vol+ (long press) | Volume up | Switch to next audio profile |
| Vol- (long press) | Volume down | Speed dial a fixed number |

### Implement long-press

```python
_press_times = {}

def dispatch(action):
    global _last_action
    now = time.time()

    if action == "RELEASE":
        for btn, press_time in list(_press_times.items()):
            held = now - press_time
            if held > 1.5:
                log(f"LONG PRESS: {btn} ({held:.1f}s)")
                handle_long_press(btn)
            else:
                handle_short_press(btn)
        _press_times.clear()
        return

    if now - _last_action < DEBOUNCE_SEC:
        return
    _last_action = now
    _press_times[action] = now

def handle_long_press(action):
    if action == "VOL_UP":
        # Switch audio profile
        pass
    elif action == "VOL_DOWN":
        # Speed dial
        subprocess.run([
            "sudo", "/usr/sbin/asterisk", "-rx",
            "channel originate Console/easycall extension 1001@from-internal"
        ])

def handle_short_press(action):
    fn = ACTIONS.get(action)
    if fn:
        fn()
```

## Mod 2: LED feedback (hardware hack)

EasyCall has a blue LED ring that's normally controlled by firmware.
It **cannot** be controlled via software (no HID output reports for LED).

**Hardware hack:** Solder a transistor onto the LED supply and control it via GPIO:

1. Open the speakerphone case (4 screws under rubber feet)
2. Find the LED anode on the PCB
3. Disconnect original supply, connect an NPN transistor (base via 1kΩ to RPi GPIO)
4. Control GPIO from Python:

```python
import RPi.GPIO as GPIO
LED_PIN = 17
GPIO.setmode(GPIO.BCM)
GPIO.setup(LED_PIN, GPIO.OUT)

def led_on():  GPIO.output(LED_PIN, True)
def led_off(): GPIO.output(LED_PIN, False)
```

## Mod 3: DTMF via buttons

Add DTMF tone sending during active calls:

```python
def send_dtmf(digit):
    """Send DTMF via AMI during an active call"""
    channels = [c for c in active_channels if MY_EXTENSION in c]
    for ch in channels:
        ami._send(
            f"Action: PlayDTMF\r\n"
            f"Channel: {ch}\r\n"
            f"Digit: {digit}\r\n\r\n"
        )
```

## Mod 4: Multiroom audio

Use EasyCall as a multiroom speaker with Snapcast:

```bash
# Install Snapclient
sudo apt install snapclient

# Configure to use EasyCall
sudo tee /etc/default/snapclient << 'EOF'
SNAPCLIENT_OPTS="-s Speakerphone --hostID easycall"
EOF

sudo systemctl enable snapclient
```

## Mod 5: Walkie-talkie mode

Push-to-talk between two EasyCall devices (or EasyCall + mobile phone):

```python
def do_ptt():
    """Push-to-talk: hold MUTE to talk"""
    # Originate call to the other device
    subprocess.run([
        "sudo", "/usr/sbin/asterisk", "-rx",
        "channel originate PJSIP/1001 application MixMonitor(/tmp/ptt.wav)"
    ])
```

## Mod 6: Conference bridge button

Use the ANSWER button to join a permanent conference:

```python
def do_conference():
    """Join conference room 100"""
    subprocess.run([
        "sudo", "/usr/sbin/asterisk", "-rx",
        "channel originate Console/easycall extension 100@conferences"
    ])
```

## Mixer tweaks for better audio quality

### Optimal VoIP profile

```bash
# Clearer speech, less background noise
amixer -c 2 sset 'Speaker' 65%
amixer -c 2 sset 'Mic' 85% cap
amixer -c 2 sset 'Auto Gain Control' on
amixer -c 2 sset 'Bass Boost' off
amixer -c 2 sset 'Bass' 40%
amixer -c 2 sset 'Treble' 65%
```

### Music/media profile

```bash
# More bass, higher volume
amixer -c 2 sset 'Speaker' 85%
amixer -c 2 sset 'Bass Boost' on
amixer -c 2 sset 'Bass' 70%
amixer -c 2 sset 'Treble' 50%
```

### Profile switching script

```bash
#!/bin/bash
# /opt/easycall/audio-profile.sh
case "$1" in
  voip)
    amixer -c 2 sset 'Speaker' 65% -q
    amixer -c 2 sset 'Bass Boost' off -q
    amixer -c 2 sset 'Bass' 40% -q
    amixer -c 2 sset 'Treble' 65% -q
    echo "VoIP profile activated"
    ;;
  music)
    amixer -c 2 sset 'Speaker' 85% -q
    amixer -c 2 sset 'Bass Boost' on -q
    amixer -c 2 sset 'Bass' 70% -q
    amixer -c 2 sset 'Treble' 50% -q
    echo "Music profile activated"
    ;;
esac
```

## Security

- `easycall_full.py` runs as root (required for `usbhid-dump`). Consider restricting with a dedicated user + udev permissions.
- AMI credentials are hardcoded — use environment variables or a config file in production.
- The log file (`/var/log/easycall.log`) is not rotated automatically. Add logrotate:

```bash
sudo tee /etc/logrotate.d/easycall << 'EOF'
/var/log/easycall.log {
    weekly
    rotate 4
    compress
    missingok
    notifempty
}
EOF
```

## Links

- [Logitech EasyCall product page (archived)](https://web.archive.org/web/2012/https://www.logitech.com/en-us/product/easycall-desktop)
- [USB HID Usage Tables (usb.org)](https://usb.org/document-library/hid-usage-tables-15)
- [baresip documentation](https://github.com/baresip/baresip)
- [Asterisk AMI documentation](https://docs.asterisk.org/Configuration/Interfaces/Asterisk-Manager-Interface-AMI/)
