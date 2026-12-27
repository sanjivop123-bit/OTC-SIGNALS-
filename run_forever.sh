#!/data/data/com.termux/files/usr/bin/bash
# Keeps the OTC bot running 24h: restarts it if it crashes or freezes (no log activity for 20 minutes).
cd "$(dirname "$0")"
termux-wake-lock 2>/dev/null
[ -f .env ] && . ./.env
while true; do
  echo "$(date '+%F %T') starting bot" >> watchdog.log
  python -W ignore -c "import asyncio, runpy; asyncio.set_event_loop(asyncio.new_event_loop()); runpy.run_path('run.py', run_name='__main__')" >> bot.log 2>&1 &
  PID=$!
  while kill -0 "$PID" 2>/dev/null; do
    sleep 60
    AGE=$(( $(date +%s) - $(stat -c %Y bot.log 2>/dev/null || date +%s) ))
    if [ "$AGE" -gt 1200 ]; then
      echo "$(date '+%F %T') no log activity for ${AGE}s - killing frozen bot" >> watchdog.log
      kill -9 "$PID" 2>/dev/null
    fi
  done
  wait "$PID" 2>/dev/null
  echo "$(date '+%F %T') bot exited (code $?) - restart in 10s" >> watchdog.log
  sleep 10
done
