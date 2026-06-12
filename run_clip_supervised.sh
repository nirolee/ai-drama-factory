#!/bin/bash
# clip 阶段挂机监工：编排器幂等可续跑，卡死(20min无新片)自动重启。
# SMB 断线容错：数不到文件时不当作0退出，等待重连。
WS=/mnt/home_niro/drama-series/parallel_life
SHOTS=$WS/episodes/ep001/shots
LOG=/tmp/clip_supervised.log
cd ~/projects/drama-factory || exit 1
echo "=== 监工启动 $(date) ===" >> "$LOG"

count_clips() { ls "$SHOTS"/E01-S*/clip.mp4 2>/dev/null | wc -l; }
smb_alive() { timeout 6 ls "$WS/series.json" >/dev/null 2>&1; }

for attempt in $(seq 1 80); do
  # SMB 断线则等待重连，不退出
  if ! smb_alive; then
    echo "[$(date +%H:%M)] SMB 断，等 30s 重连" >> "$LOG"; sleep 30; continue
  fi
  done_n=$(count_clips)
  echo "[$(date +%H:%M)] 第 $attempt 轮，已完成 $done_n/55" >> "$LOG"
  [ "$done_n" -ge 55 ] && { echo "全部完成" >> "$LOG"; break; }

  pkill -9 -f "drama episode run" 2>/dev/null; sleep 2
  DRAMA_WORKSPACE=$WS .venv/bin/drama episode run 1 --stages clip --retry-failed >> "$LOG" 2>&1 &
  PID=$!

  # 看门狗：20min(=10×120s)无新片判卡死
  last=$done_n; stall=0
  while kill -0 $PID 2>/dev/null; do
    sleep 120
    smb_alive || { echo "[$(date +%H:%M)] SMB 抖动，跳过本次计数" >> "$LOG"; continue; }
    now=$(count_clips)
    if [ "$now" -gt "$last" ]; then last=$now; stall=0
    else stall=$((stall+1)); echo "[$(date +%H:%M)] 无进度 ${stall}/10 (停在 $now)" >> "$LOG"; fi
    if [ "$stall" -ge 10 ]; then
      echo "[$(date +%H:%M)] 判定卡死，重启" >> "$LOG"
      kill -9 $PID 2>/dev/null; pkill -9 -f "drama episode run" 2>/dev/null; break
    fi
  done
  sleep 5
done
echo "=== 监工结束 $(date)，完成 $(count_clips)/55 ===" >> "$LOG"
