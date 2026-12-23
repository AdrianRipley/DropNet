#!/bin/sh
# Stands for a browser started by the program: only remembers its own process number, opens nothing.
echo $$ > "$DN_WORK/standin.pid"
sleep 12
exit 0
