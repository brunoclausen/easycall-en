#!/usr/bin/env python3
import subprocess, re, time, socket, threading, json, os
from pathlib import Path

HID_CMD        = ["usbhid-dump", "-m", "046d:c51c", "-e", "stream"]
LOG_FILE       = Path("/var/log/easycall.log")
DEBOUNCE_SEC   = 0.20
BARESIP_HOST   = "127.0.0.1"
BARESIP_PORT   = 4444
AMI_HOST       = "127.0.0.1"
AMI_PORT       = 5038
AMI_USER       = os.environ.get("AMI_USER", "admin")
AMI_SECRET     = os.environ.get("AMI_SECRET", "CHANGE_ME")
MY_EXTENSION   = "1007"

BUTTONS = {
    "03 31 10 00 00": "ANSWER",
    "03 32 10 00 00": "HANGUP",
    "03 E9 00 00 00": "VOL_UP",
    "03 EA 00 00 00": "VOL_DOWN",
    "03 38 10 00 00": "MUTE",
    "03 00 00 00 00": "RELEASE",
}
HEXLINE = re.compile(r'^\s*([0-9A-Fa-f]{2}(?:\s+[0-9A-Fa-f]{2})+)\s*$')

active_channels = {}
_ami_lock       = threading.Lock()
_last_action    = 0.0
_ringing        = False

def log(msg):
    ts   = time.strftime("%Y-%m-%d %H:%M:%S")
    line = "[{}] {}".format(ts, msg)
    print(line, flush=True)
    try:
        with LOG_FILE.open("a") as f:
            f.write(line + "\n")
    except Exception:
        pass

def baresip_cmd(cmd):
    try:
        s = socket.create_connection((BARESIP_HOST, BARESIP_PORT), timeout=1.5)
        payload = json.dumps({"command": cmd.lstrip("/"), "params": ""}).encode()
        length = str(len(payload)).encode()
        ns = length + b":" + payload + b","
        s.sendall(ns)
        s.settimeout(1)
        try:
            resp = s.recv(4096).decode(errors="replace")
            log("[baresip] {} -> {}".format(cmd, resp.strip()))
        except Exception:
            log("[baresip] {} (intet svar)".format(cmd))
        s.close()
        return True
    except Exception as e:
        log("[baresip] Ikke tilgaengelig ({})".format(e))
        return False

class AMIClient(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.sock   = None
        self.ready  = False

    def connect(self):
        try:
            self.sock = socket.create_connection((AMI_HOST, AMI_PORT), timeout=5)
            self.sock.settimeout(None)
            self._send(
                "Action: Login\r\n"
                "Username: {}\r\n"
                "Secret: {}\r\n"
                "Events: call,cdr\r\n\r\n".format(AMI_USER, AMI_SECRET)
            )
            self.ready = True
            log("[AMI] Forbundet")
        except Exception as e:
            log("[AMI] Forbindelsesfejl: {}".format(e))

    def _send(self, text):
        if self.sock:
            try:
                self.sock.sendall(text.encode())
            except Exception as e:
                log("[AMI] Send fejl: {}".format(e))

    def hangup_extension(self, ext):
        with _ami_lock:
            channels = [c for c, d in active_channels.items()
                        if ext in c and d.get("state") in ("Up","Ring","Ringing")]
        if not channels:
            log("[AMI] Ingen aktive kanaler for {}".format(ext))
            return
        for ch in channels:
            log("[AMI] Hangup {}".format(ch))
            self._send("Action: Hangup\r\nChannel: {}\r\n\r\n".format(ch))

    def run(self):
        buf = ""
        while True:
            if not self.sock:
                time.sleep(3)
                self.connect()
                if not self.sock:
                    continue
            try:
                data = self.sock.recv(4096).decode(errors="replace")
                if not data:
                    raise ConnectionResetError
                buf += data
                while "\r\n\r\n" in buf:
                    msg, buf = buf.split("\r\n\r\n", 1)
                    self._parse(msg)
            except Exception as e:
                log("[AMI] Forbindelse mistet: {}".format(e))
                self.sock = None
                self.ready = False
                time.sleep(3)
                self.connect()

    def _parse(self, msg):
        global _ringing
        fields = {}
        for line in msg.strip().split("\r\n"):
            if ":" in line:
                k, _, v = line.partition(":")
                fields[k.strip()] = v.strip()

        event = fields.get("Event", "")
        ch    = fields.get("Channel", "")
        if not ch:
            return

        if event == "Newchannel":
            state = fields.get("ChannelStateDesc", "")
            with _ami_lock:
                active_channels[ch] = {
                    "state"   : state,
                    "linkedid": fields.get("Linkedid", ""),
                }
            # Ring kun ved indgaaende (Ringing/Ring tilstand)
            if MY_EXTENSION in ch and state in ("Ring", "Ringing", ""):
                _ringing = True
                ring_start()

        elif event in ("Newstate", "ChannelStateChange"):
            state = fields.get("ChannelStateDesc", "")
            with _ami_lock:
                if ch in active_channels:
                    active_channels[ch]["state"] = state
            # Opkald besvaret -> stop ring
            if MY_EXTENSION in ch and state == "Up":
                _ringing = False
                ring_stop()

        elif event == "Hangup":
            with _ami_lock:
                active_channels.pop(ch, None)
                still_active = any(MY_EXTENSION in c for c in active_channels)
            if not still_active:
                _ringing = False
                ring_stop()

ami = AMIClient()

_ring_proc = None

def ring_start():
    global _ring_proc
    if _ring_proc and _ring_proc.poll() is None:
        return
    try:
        _ring_proc = subprocess.Popen(
            ["sh", "-c",
             "while true; do aplay -D plughw:Speakerphone /usr/share/baresip/ring.wav -q 2>/dev/null; sleep 0.3; done"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        log("[ring] starter")
    except Exception as e:
        log("[ring] fejl: " + str(e))

def ring_stop():
    global _ring_proc
    if _ring_proc:
        try:
            _ring_proc.terminate()
            _ring_proc = None
            log("[ring] stoppet")
        except: pass

def do_answer():
    log("ANSWER")
    ring_stop()
    if not baresip_cmd("/accept"):
        log("baresip utilgaengelig - ingen handling")

def do_hangup():
    log("HANGUP")
    ring_stop()
    baresip_cmd("/hangup")
    if ami.ready:
        ami.hangup_extension(MY_EXTENSION)

def _vol_adjust(delta):
    try:
        r = subprocess.run(["amixer", "-c", "2", "cget", "numid=6"], capture_output=True, text=True)
        for line in r.stdout.splitlines():
            if ": values=" in line:
                v = int(line.split("=",1)[1].split(",")[0])
                nv = max(0, min(44, v + delta))
                subprocess.run(["amixer", "-c", "2", "cset", "numid=6", "{},{}".format(nv, nv)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                break
    except Exception as e:
        log("vol fejl: {}".format(e))

def do_vol_up():
    _vol_adjust(2)
    log("VOL+")

def do_vol_down():
    _vol_adjust(-2)
    log("VOL-")

def do_mute():
    subprocess.run(["amixer", "-c", "2", "cset", "numid=11", "toggle"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    log("MUTE")

ACTIONS = {
    "ANSWER"  : do_answer,
    "HANGUP"  : do_hangup,
    "VOL_UP"  : do_vol_up,
    "VOL_DOWN": do_vol_down,
    "MUTE"    : do_mute,
}

def dispatch(action):
    global _last_action
    now = time.time()
    if now - _last_action < DEBOUNCE_SEC:
        return
    _last_action = now
    fn = ACTIONS.get(action)
    if fn:
        fn()

def main():
    log("EasyCall starter")
    log("HID: 046d:c51c  |  baresip: {}:{}  |  ext: {}".format(BARESIP_HOST, BARESIP_PORT, MY_EXTENSION))
    ami.connect()
    ami.start()

    last_data = None
    while True:
        try:
            proc = subprocess.Popen(
                HID_CMD, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1
            )
            for line in proc.stdout:
                m = HEXLINE.match(line)
                if not m:
                    continue
                data = " ".join(p.upper() for p in m.group(1).split())
                if data == last_data:
                    continue
                last_data = data
                action = BUTTONS.get(data, "UNKNOWN")
                log("HID {} -> {}".format(data, action))
                if action not in ("UNKNOWN", "RELEASE"):
                    dispatch(action)
        except KeyboardInterrupt:
            log("Stoppet")
            break
        except Exception as e:
            log("Loop fejl: {}".format(e))
            time.sleep(2)

if __name__ == "__main__":
    main()
