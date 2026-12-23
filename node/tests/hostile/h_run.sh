#!/bin/bash
# usage: h_run.sh NODE_SOURCE PYTHON WORK   — runs h_sandbox.py in transient user units, today's options and stricter ones.
C=$1; P=$2; W=$3; HERE=$(dirname "$(readlink -f "$0")"); VENV=$(dirname "$(dirname "$P")")
rm -rf "$W/sb"; mkdir -p "$W/sb/else" "$W/sb/d1" "$W/sb/d2"; chmod 700 "$W/sb/d1" "$W/sb/d2"
common=(--user --wait --collect --pipe --quiet --setenv=PYTHONPATH="$C" --setenv=DN_SERVICE=_dnrn4bsb._tcp.local.
        -p UMask=0077 -p NoNewPrivileges=yes -p "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK")
echo "== as the unit is today"
systemd-run "${common[@]}" "$P" -P "$HERE/h_sandbox.py" "$W/sb/d1" "$W/sb/else" 2>&1 | tail -24; echo "exit ${PIPESTATUS[0]}"
echo "== stricter"
strict=(-p ProtectSystem=strict -p ProtectHome=tmpfs -p "BindPaths=$W/sb/d2" -p "BindReadOnlyPaths=$VENV $C $HERE"
        -p PrivateTmp=yes -p PrivateDevices=yes -p ProtectKernelTunables=yes -p ProtectKernelModules=yes
        -p ProtectKernelLogs=yes -p ProtectControlGroups=yes -p ProtectClock=yes -p ProtectHostname=yes
        -p RestrictNamespaces=yes -p LockPersonality=yes -p MemoryDenyWriteExecute=yes -p RestrictRealtime=yes
        -p RestrictSUIDSGID=yes -p SystemCallArchitectures=native -p "SystemCallFilter=@system-service"
        -p "SystemCallFilter=~@privileged @resources" -p CapabilityBoundingSet= -p ProtectProc=invisible
        -p ProcSubset=pid -p MemoryMax=300M -p TasksMax=64 -p LimitNOFILE=512
        -p IPAddressDeny=any -p "IPAddressAllow=127.0.0.1 224.0.0.251")
systemd-run "${common[@]}" "${strict[@]}" "$P" -P "$HERE/h_sandbox.py" "$W/sb/d2" "$W/sb/else" 2>&1 | tail -24; echo "exit ${PIPESTATUS[0]}"
ls "$W/sb/else"
