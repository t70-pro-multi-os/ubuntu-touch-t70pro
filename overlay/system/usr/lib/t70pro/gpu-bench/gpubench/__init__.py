# gpubench: the GPU bench kit behind t70pro-gpu-bench.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Like-for-like measurement of the two GPU stacks of the tablet.

SCHEMA is the version of every record the kit writes (plan, result,
state file, report). A reader refuses a record of another version instead
of guessing at its fields.
"""
SCHEMA = 1
