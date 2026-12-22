#!/usr/bin/env bash
# Read-only resource snapshot for the scheduler. Prints one JSON object.
# Usage: measure.sh [per_agent_cpu=1] [per_agent_mem_gb=2] [reserve_cpu=2] [reserve_mem_gb=4]
# Changes nothing and kills nothing.
set -u
PER_CPU="${1:-1}"; PER_MEM="${2:-2}"; RES_CPU="${3:-2}"; RES_MEM="${4:-4}"
OS="$(uname -s)"
if [ "$OS" = "Darwin" ]; then
  CORES=$(sysctl -n hw.ncpu)
  MEM_TOTAL_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
  PAGE=$(vm_stat | awk '/page size of/ {print $8}')
  FREE_PAGES=$(vm_stat | awk '/Pages free|Pages inactive|Pages speculative/ {gsub("\\.","",$NF); s+=$NF} END{print s+0}')
  MEM_FREE_GB=$(( FREE_PAGES * ${PAGE:-4096} / 1073741824 ))
  LOAD1=$(sysctl -n vm.loadavg | awk '{print $2}')
else
  CORES=$(nproc)
  MEM_TOTAL_GB=$(( $(awk '/MemTotal/ {print $2}' /proc/meminfo) / 1048576 ))
  MEM_FREE_GB=$(( $(awk '/MemAvailable/ {print $2}' /proc/meminfo) / 1048576 ))
  LOAD1=$(awk '{print $1}' /proc/loadavg)
fi
# Disk is measured on the home volume (worktrees and boards live there), not the caller's cwd.
DISK_FREE_GB=$(( $(df -k "$HOME" | awk 'NR==2 {print $4}') / 1048576 ))
# macOS pgrep has no -c; count lines instead (works on both).
AGENTS=$(pgrep -f 'hermes' 2>/dev/null | wc -l | tr -d ' '); AGENTS=${AGENTS:-0}
SWAP_USED_MB=0
if [ "$OS" = "Darwin" ]; then SWAP_USED_MB=$(sysctl -n vm.swapusage | awk '{for(i=1;i<=NF;i++) if($i=="used"){v=$(i+2); sub(/M$/,"",v); print int(v)}}'); fi
SWAP_USED_MB=${SWAP_USED_MB:-0}
HARD_CEILING="${SCALE_UP_CEILING:-12}"
DOCKER=0; command -v docker >/dev/null && DOCKER=$(docker ps -q 2>/dev/null | wc -l | tr -d ' ')
BY_CPU=$(( (CORES - RES_CPU) / PER_CPU ))
BY_MEM=$(( (MEM_FREE_GB - RES_MEM) / PER_MEM ))
[ "$BY_CPU" -lt 1 ] && BY_CPU=1
[ "$BY_MEM" -lt 1 ] && BY_MEM=1
REC=$(( BY_CPU < BY_MEM ? BY_CPU : BY_MEM ))
[ "$REC" -gt "$HARD_CEILING" ] && REC=$HARD_CEILING
cat <<JSON
{"os":"$OS","cores":$CORES,"load1":$LOAD1,"mem_total_gb":$MEM_TOTAL_GB,"mem_free_gb":$MEM_FREE_GB,"disk_free_gb":$DISK_FREE_GB,"hermes_processes":$AGENTS,"docker_containers":$DOCKER,"swap_used_mb":$SWAP_USED_MB,"hard_ceiling":$HARD_CEILING,"limit_by_cpu":$BY_CPU,"limit_by_mem":$BY_MEM,"recommended_max_agents":$REC}
JSON
