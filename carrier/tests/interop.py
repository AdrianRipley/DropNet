# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the project's carrier scenarios and a route across restarts."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "protocol" / "interop"))
from run import by_file, cancelled, carried, expect, friends, later, meet, MINUTE, run


def disconnected(a, c, b):
    to_b, to_a = friends(a, b)
    text = "abc" * 250
    expect(a("send", contact=to_b, text=text, days=3)["result"], "saved", "send")
    meet(c, a, "moved")
    c.restart()
    expect(c("overview")["carried"], 1, "persisted")
    meet(b, c, "moved")
    expect(b.texts(to_a), [text], "delivered body")
    expect(a.states(to_b)[text], "travelling", "before receipt")
    later(61 * MINUTE, a, c, b)
    meet(c, b, "moved")
    c.restart()
    expect(c("overview")["carried"], 0, "persisted closure")
    expect(c("export")["items"], 1, "one receipt")
    meet(a, c, "moved")
    expect(a.states(to_b)[text], "delivered", "receipt")


commands = {"python": "python3 node/scripts/interop_node.py",
            "c": "python3 carrier/host/interop.py",
            "kotlin": "java -Xmx112m -cp " + Path("android/core/build/interop.classpath").read_text().strip()
                      + " org.dropnet.core.InteropNodeKt"}
for scenario in (carried, disconnected, cancelled, by_file):
    *_, error = run(scenario, commands, ("python", "c", "kotlin"))
    if error:
        raise SystemExit(error)
    print(scenario.__name__, "with Python, C and Kotlin OK")
