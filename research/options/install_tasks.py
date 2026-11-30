# -*- coding: utf-8 -*-
"""Register Windows Scheduled Tasks for CZCE intraday option Bid/Ask collection (F1d).

Why local tasks:
- GitHub Actions ``schedule`` cron in this repo routinely lags 9–12 hours, missing the
  09:00–15:00 CST CZCE day session and capturing stale post-close books.
- Two weekday shots at **14:30 CST** and **14:50 CST** hit the liquid afternoon close window
  before 15:00 CST, with ``StartWhenAvailable=false`` + ``--min-session intraday`` so a
  sleeping machine waking up after 15:00 can NEVER write a post-close book as intraday.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[2]

TASKS: dict[str, tuple[str, str]] = {
    "CTA_Options_Intraday_1430": ("14:30", "14:30 CST primary intraday shot"),
    "CTA_Options_Intraday_1450": ("14:50", "14:50 CST backup intraday shot before 15:00 close"),
}

COLLECT_ARGS = (
    "scripts/run_options_chain_collect.py "
    "--codes CF,SR,MA --tq-live-only --dual-month "
    "--min-session intraday --deadline 45 --write-gate"
)

# Read-only post-collection health check (plan ops): runs after the 14:50 backup shot.
HEALTH_ARGS = "scripts/options_intraday_health.py"
HEALTH_TASKS: dict[str, tuple[str, str]] = {
    "CTA_Options_Health_1510": ("15:10", "15:10 CST read-only intraday collection health check"),
}


def _task_args(name: str) -> str:
    return HEALTH_ARGS if name in HEALTH_TASKS else COLLECT_ARGS

XML_TEMPLATE = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>CTA options live Bid/Ask intraday collector ({desc})</Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-12-01T{time}:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByWeek>
        <DaysOfWeek><Monday /><Tuesday /><Wednesday /><Thursday /><Friday /></DaysOfWeek>
        <WeeksInterval>1</WeeksInterval>
      </ScheduleByWeek>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <WakeToRun>true</WakeToRun>
    <StartWhenAvailable>false</StartWhenAvailable>
    <ExecutionTimeLimit>PT15M</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{python}</Command>
      <Arguments>{args}</Arguments>
      <WorkingDirectory>{cwd}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def task_xml(
    time_hm: str,
    desc: str,
    *,
    python_exe: str | None = None,
    cwd: Path | None = None,
    args: str | None = None,
) -> str:
    return XML_TEMPLATE.format(
        desc=desc,
        time=time_hm,
        python=python_exe or sys.executable,
        args=args or COLLECT_ARGS,
        cwd=str(cwd or ROOT),
    )


def _all_tasks() -> dict[str, tuple[str, str]]:
    return {**TASKS, **HEALTH_TASKS}


def install(log: Callable[[str], None] = print) -> dict[str, int]:
    tmp = Path(tempfile.mkdtemp(prefix="cta_opt_tasks_"))
    codes: dict[str, int] = {}
    for name, (time_hm, desc) in _all_tasks().items():
        xml_path = tmp / f"{name}.xml"
        xml_path.write_text(task_xml(time_hm, desc, args=_task_args(name)), encoding="utf-16")
        r = subprocess.run(
            ["schtasks", "/Create", "/TN", name, "/XML", str(xml_path), "/F"],
            capture_output=True,
            text=True,
        )
        codes[name] = r.returncode
        log(f"schtasks {name} {time_hm}: rc={r.returncode} {r.stdout.strip()} {r.stderr.strip()}")
    return codes


def query_status(log: Callable[[str], None] = print) -> dict[str, int]:
    codes: dict[str, int] = {}
    for name in _all_tasks():
        r = subprocess.run(
            ["schtasks", "/Query", "/TN", name, "/FO", "LIST"],
            capture_output=True,
            text=True,
        )
        codes[name] = r.returncode
        log(f"=== {name} (rc={r.returncode}) ===\n{r.stdout.strip() or r.stderr.strip()}")
    return codes


def uninstall(log: Callable[[str], None] = print) -> dict[str, int]:
    codes: dict[str, int] = {}
    for name in _all_tasks():
        r = subprocess.run(
            ["schtasks", "/Delete", "/TN", name, "/F"],
            capture_output=True,
            text=True,
        )
        codes[name] = r.returncode
        log(f"schtasks delete {name}: rc={r.returncode} {r.stdout.strip()} {r.stderr.strip()}")
    return codes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="print generated Task XML without registering")
    ap.add_argument("--status", action="store_true", help="query installed task status")
    ap.add_argument("--uninstall", action="store_true", help="remove scheduled tasks")
    args = ap.parse_args()

    if args.dry_run:
        for name, (time_hm, desc) in _all_tasks().items():
            print(f"--- {name} ({time_hm}) ---")
            print(task_xml(time_hm, desc, args=_task_args(name)))
        return 0
    if args.status:
        codes = query_status()
        return 0 if all(rc == 0 for rc in codes.values()) else 1
    if args.uninstall:
        uninstall()
        return 0
    codes = install()
    return 0 if all(rc == 0 for rc in codes.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
