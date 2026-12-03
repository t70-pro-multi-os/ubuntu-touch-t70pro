# gpubench.report: the text of a round's comparison
# SPDX-License-Identifier: GPL-3.0-or-later
"""REPORT.txt from the dict compare.analyse() returns (which is also
report.json, so both hold the same numbers).

Plain text of at most 100 columns, in this order: (1) the round, the plan's
checksum, the boots with stack, chip, kernel and image, whether each
bracket exists; (2) run conditions that differed between the boots; (3) the
summary per workload: the "as shipped" result and the equal-clock line;
(4) every cross comparison as a table, each line followed by its notes and
its scene lines; (5) the within comparisons; (6) the clock sweep; (7) every
step without a valid result, with its rules; (8) the counts per verdict.

Frames per second are medians of the intervals' middles. ratio is K/H
(a/b in a within comparison); L and U are its one-sided 95 % bounds, which
take the worst ends of the printed figures' intervals.
"""
import textwrap

WIDTH = 100
TABLE = ("  {workload:<16} {variant:<13} {size:<9} {n_h:>3}{n_k:>3} {median_h:>8} {median_k:>8}"
         " {ratio:>6} {lower:>6} {upper:>6} {verdict:<9}")
SCENE_KEY = 36
SCENE = ("      {key:<36} {n_h:>3}{n_k:>3} {median_h:>8} {median_k:>8}"
         " {ratio:>6} {lower:>6} {upper:>6} {verdict:<9}")


def _fit(text, width):
    text = "-" if text in (None, "") else str(text)
    return text if len(text) <= width else text[:width - 1] + "~"


def _fps(value):
    if value is None:
        return "-"
    return "%.1f" % value if value < 99999.5 else "%.0f" % value


def _r(value):
    return "-" if value is None else "%.3f" % value


def _wrap(text, indent=6, more=8):
    return textwrap.wrap(text, WIDTH, initial_indent=" " * indent,
                         subsequent_indent=" " * more, break_on_hyphens=False) or [""]


def _heading(number, title):
    return ["", "%d. %s" % (number, title), "-" * min(WIDTH, len(title) + 4)]


def _counts(counter):
    if not counter:
        return "none"
    order = ["PASS", "FAIL", "UNDECIDED", "VOID", "-"]
    keys = sorted(counter, key=lambda k: (order.index(k) if k in order else len(order), str(k)))
    return ", ".join("%s %d" % (k, counter[k]) for k in keys)


def _header(a):
    out = ["GPU bench report, round %s" % a["round"],
           "plan sha256 %s" % (a.get("plan_sha256") or "unknown")]
    if a.get("rejudged"):
        out.append("re-judged: void rules, patterns and statistics of the plan with sha256 %s"
                   % a.get("judge_plan_sha256"))
    elif a.get("judge_plan_sha256") and a.get("judge_plan_sha256") != a.get("plan_sha256"):
        out.append("statistics and comparisons of the plan with sha256 %s" % a["judge_plan_sha256"])
    s = a.get("stats") or {}
    margin = s.get("margin", 0.98)
    out += _wrap("statistics: margin %s, scene floor %s, bracket tolerance %s, instrument "
                 "tolerance %s, at least %s valid results per side, H at its top required %s, "
                 "vkmark equal trusted %s, indirect shell readings admitted %s" % (
                     margin, s.get("scene_floor"), s.get("bracket_tolerance"),
                     s.get("instrument_tolerance", 0.005),
                     s.get("min_valid"), s.get("require_h_top"), s.get("vk_equal_trust"),
                     s.get("indirect_shell_ok")), 0, 2)
    if isinstance(margin, (int, float)) and margin < 1.0:
        out += _wrap("verdict rule: PASS means K/H lower 95 %% bound L >= %.2f (K at most %.0f %% "
                     "slower, with H bracket); pass --plan with margin 1.0 to require K >= H"
                     % (margin, (1.0 - margin) * 100.0), 0, 2)
    else:
        out += _wrap("verdict rule: PASS means K/H lower 95 %% bound L >= %s (with H bracket)"
                     % margin, 0, 2)
    out += _heading(1, "Boots")
    for boot in a.get("boots") or []:
        if not boot["dirs"]:
            out.append("  %-4s stack %s: no records" % (boot["boot"], boot.get("mode") or "?"))
            continue
        for d in boot["dirs"]:
            out += _wrap("%-4s stack %s, %s (boot id %s), chip %s, kernel %s, image %s, %s" % (
                boot["boot"], d.get("mode") or boot.get("mode") or "?", d["dir"],
                d.get("boot_id") or "?", d.get("chip") or "?", d.get("kernel") or "?",
                d.get("image") or "?", d.get("end") or "not ended"), 2, 7)
    for comp in a.get("comparisons") or []:
        br = comp.get("bracket")
        if br:
            out.append("  bracket of %s: %s and %s, %s" % (
                comp["name"], "/".join(br["first"]), "/".join(br["second"]),
                "has results" if comp.get("bracket_exists") else "no results in the second"))
        else:
            out.append("  %s has no bracket: judged lines cannot PASS" % comp["name"])
    return out


def _differences(a):
    out = _heading(2, "Conditions that differed between the boots")
    same = []
    for d in a.get("differences") or []:
        values = " | ".join("%s %s" % (boot, "/".join(str(v) for v in vs))
                            for boot, vs in d["values"].items())
        if d["differs"]:
            out += _wrap("%s: %s" % (d["what"], values), 2, 6)
        else:
            same.append("%s %s" % (d["what"], "/".join(
                str(v) for v in next(iter(d["values"].values())))))
    if len(out) == 3:
        out.append("  none")
    if same:
        out += _wrap("the same in every boot: " + "; ".join(same), 2, 6)
    return out


def _summary(a):
    out = _heading(3, "Summary")
    margin = (a.get("stats") or {}).get("margin", 0.98)
    out.append("  PASS means K/H lower bound >= %s (with H bracket)" % margin)
    out.append("  %-16s %-13s %-9s %-11s %-11s %s" % ("workload", "variant", "size", "as shipped",
                                                      "equal clock", "notes"))
    for row in a.get("summary") or []:
        notes = list(row.get("notes") or [])
        if not row.get("judged"):
            notes.insert(0, "not judged")
        text = "  %-16s %-13s %-9s %-11s %-11s %s" % (
            _fit(row["workload"], 16), _fit(row.get("variant"), 13), _fit(row.get("size"), 9),
            _fit(row.get("as_shipped"), 11), _fit(row.get("equal_clock"), 11), "; ".join(notes))
        out += textwrap.wrap(text, WIDTH, subsequent_indent=" " * 67) or [text]
    for check in a.get("instrument_costs") or []:
        if check.get("void"):
            detail = "VOID (%s)" % check["void"]
        else:
            detail = "ratio %s [%s, %s] (%s)" % (
                _r(check.get("ratio")), _r(check.get("lower")), _r(check.get("upper")),
                "within tolerance" if check.get("ok") else "outside tolerance")
        out += _wrap("instrument cost %s (%s %s): %s"
                     % (check.get("name"), check.get("stack"), check.get("instrument"), detail), 2, 6)
    return out


def _line_row(line):
    return TABLE.format(
        workload=_fit(line["workload"], 16), variant=_fit(line.get("variant"), 13),
        size=_fit(line.get("size"), 9), n_h=line.get("n_h", 0), n_k=line.get("n_k", 0),
        median_h=_fps(line.get("median_h")), median_k=_fps(line.get("median_k")),
        ratio=_r(line.get("ratio")), lower=_r(line.get("lower")), upper=_r(line.get("upper")),
        verdict=_fit(line.get("verdict"), 9)).rstrip()


def _scene_rows(scene):
    key = scene.get("key") or ""
    out = []
    if len(key) > SCENE_KEY:
        out += _wrap(key, 6, 8)
        key = ""
    if scene.get("status") != "ok":
        out.append(("      %-36s %s" % (key, scene.get("status"))).rstrip())
        return out
    verdict = scene.get("verdict") or ""
    if scene.get("ratio_of_medians") is not None:
        verdict = "%s %.3f" % (verdict, scene["ratio_of_medians"]) if verdict else "%.3f" % scene["ratio_of_medians"]
    out.append(SCENE.format(
        key=key, n_h=scene.get("n_h", 0), n_k=scene.get("n_k", 0),
        median_h=_fps(scene.get("median_h")), median_k=_fps(scene.get("median_k")),
        ratio=_r(scene.get("ratio")), lower=_r(scene.get("lower")), upper=_r(scene.get("upper")),
        verdict=verdict).rstrip())
    return out


def _comparisons(a):
    out = _heading(4, "Comparisons of the stacks")
    for comp in a.get("comparisons") or []:
        br = comp.get("bracket")
        out.append("")
        out += _wrap("%s: K %s against H %s, role %s%s" % (
            comp["name"], "/".join(comp["k"]), "/".join(comp["h"]), comp.get("role"),
            ", bracket %s and %s" % ("/".join(br["first"]), "/".join(br["second"])) if br else ""), 0, 4)
        out.append(TABLE.format(workload="workload", variant="variant", size="size", n_h="nH",
                                n_k="nK", median_h="med H", median_k="med K", ratio="ratio",
                                lower="L", upper="U", verdict="verdict").rstrip())
        if not comp["lines"]:
            out.append("  no workload runs on both sides")
        for line in comp["lines"]:
            out.append(_line_row(line))
            for note in line.get("notes") or []:
                out += _wrap(note)
            if line.get("scenes"):
                out.append("      scenes (last column: verdict and K/H of the medians)")
                for scene in line["scenes"]:
                    out += _scene_rows(scene)
    return out


def _within(a):
    out = _heading(5, "Within comparisons (a against b in one stack)")
    if not a.get("within"):
        out.append("  none")
    for line in a.get("within") or []:
        out += _wrap("%s: %s against %s" % (line.get("name"), line["a"], line["b"]), 2, 6)
        if line.get("void"):
            out += _wrap("VOID " + line["void"])
            continue
        out.append("      n %d / %d, median %s / %s fps, ratio %s, L %s, U %s, %s, effect %s" % (
            line["n_a"], line["n_b"], _fps(line.get("median_a")), _fps(line.get("median_b")),
            _r(line.get("ratio")), _r(line.get("lower")), _r(line.get("upper")),
            line.get("position") or "no bound", "yes" if line.get("effect") else "no"))
        for note in line.get("notes") or []:
            out += _wrap(note)
    return out


def _sweep(a):
    out = _heading(6, "Clock sweep")
    if not a.get("sweep"):
        out.append("  none")
    for item in a.get("sweep") or []:
        out.append("  %s (%s)" % (item["workload"], item.get("variant") or "-"))
        out.append("    %5s %-6s %-5s %3s %8s  %-5s %3s %8s %6s %6s %6s" % (
            "MHz", "cond", "H", "n", "H fps", "K", "n", "K fps", "K/H", "L", "U"))
        for p in item["points"]:
            h, k = p.get("h") or {}, p.get("k") or {}
            out.append("    %5s %-6s %-5s %3s %8s  %-5s %3s %8s %6s %6s %6s" % (
                p.get("mhz") or "-", _fit(p["condition"], 6), _fit(h.get("boot"), 5),
                h.get("n", "-"), _fps(h.get("fps")), _fit(k.get("boot"), 5), k.get("n", "-"),
                _fps(k.get("fps")), _r(p.get("ratio")), _r(p.get("lower")), _r(p.get("upper"))))
            if p.get("void"):
                out += _wrap("VOID " + p["void"])
    return out


def _problems(a):
    out = _heading(7, "Steps without a valid result")
    if not a.get("problems"):
        out.append("  none")
    for p in a.get("problems") or []:
        head = "%s %s%s %s" % (p["where"], p.get("key") or "",
                               " a%s" % p["attempt"] if p.get("attempt") is not None else "",
                               p["status"])
        if p.get("rules"):
            head += ": " + ", ".join(str(r) for r in p["rules"])
        out += _wrap(head, 2, 6)
        if p.get("detail"):
            out += _wrap(str(p["detail"]))
    return out


def _totals(a):
    out = _heading(8, "Counts")
    counts = a.get("counts") or {}
    out.append("  lines of the comparisons: " + _counts(counts.get("lines")))
    out.append("  as shipped, per workload: " + _counts(counts.get("summary")))
    out.append("  exit status with --exit-verdict: %s" % a.get("exit"))
    return out


def render(a):
    """The whole report as text."""
    lines = (_header(a) + _differences(a) + _summary(a) + _comparisons(a) + _within(a)
             + _sweep(a) + _problems(a) + _totals(a))
    return "\n".join(l[:WIDTH] for l in lines) + "\n"


def render_short(a):
    """The summary and the counts: what the command prints."""
    lines = _summary(a)[1:] + _totals(a)
    return "\n".join(l[:WIDTH] for l in lines) + "\n"
