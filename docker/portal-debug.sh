#!/bin/sh
set -eu

exec xvfb-run -a -s "-screen 0 1440x900x24 -nolisten tcp" sh -eu -c '
    x11vnc -localhost -rfbport 5900 -viewonly -nosel -forever -shared -nopw -bg
    websockify --web /usr/share/novnc 0.0.0.0:7900 127.0.0.1:5900 &
    exec python portalChromium.py
'
