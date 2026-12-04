#!/bin/sh
# dbg.sh read <addr> <size> | regs | attach | close | halt | resume
case "$1" in
  attach|close|halt|resume|faults|regs) curl -s -X POST "http://127.0.0.1:8095/api/debug/$1" -H "Content-Type: application/json" -d '{}' ;;
  read) curl -s -X POST "http://127.0.0.1:8095/api/debug/read" -H "Content-Type: application/json" -d "{\"address\":\"$2\",\"size\":$3}" ;;
  *) echo "usage: $0 attach|read <addr> <size>|regs|halt|resume|close|faults" ;;
esac
echo
