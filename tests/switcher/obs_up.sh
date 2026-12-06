#!/bin/bash
pkill -f "^obs " ; pkill -f "Xvfb :77"; sleep 1; rm -f /tmp/.X77-lock
cd /tmp && LIBGL_ALWAYS_SOFTWARE=1 nohup xvfb-run -n 77 -s "-screen 0 1600x1000x24" obs --disable-shutdown-check --minimize-to-tray > /tmp/obsrun.log 2>&1 &
for i in $(seq 1 30); do sleep 1; python3.12 -c "
import obsws_python as obs
obs.ReqClient(host='localhost',port=4455,password='foxtest',timeout=2)" 2>/dev/null && { echo up; exit 0; }; done; echo fail
