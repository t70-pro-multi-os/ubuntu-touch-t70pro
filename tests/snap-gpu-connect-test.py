#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

from pathlib import Path
import runpy
import subprocess
import sys
import unittest
from unittest.mock import patch


LIBEXEC = Path(__file__).resolve().parents[1] / 'overlay/system/usr/libexec/t70pro'
sys.path.insert(0, str(LIBEXEC))
CONNECTOR = runpy.run_path(str(LIBEXEC / 'snap-gpu-connect'))
PLAN = CONNECTOR['connection_plan']
APPLY = CONNECTOR['apply_connection']
CONSUMER = 'viewer'
PLUG = 'viewer:gpu-2404'
DEFAULT = 'mesa-2404:gpu-2404'
TARGET = CONNECTOR['TARGET']


def state(*providers, target='$SNAP/gpu-2404', opengl=True):
    return {
        'plugs': [
            {'snap': CONSUMER, 'plug': 'gpu-2404', 'interface': 'content',
             'attrs': {'content': 'gpu-2404', 'target': target},
             'connections': [{'snap': entry.split(':')[0], 'slot': entry.split(':')[1]} for entry in providers]},
            {'snap': CONSUMER, 'plug': 'opengl', 'interface': 'opengl',
             'connections': [{'snap': 'core', 'slot': 'opengl'}] if opengl else []},
        ],
        'slots': [{'snap': 't70-gpu-provider', 'slot': 'gpu-2404', 'interface': 'content',
                   'attrs': {'content': 'gpu-2404'}}],
    }


class SnapGpuTest(unittest.TestCase):
    def test_connect_unbound_supported_consumer(self):
        self.assertEqual(PLAN(state(), CONSUMER, None), [('connect', PLUG, TARGET)])
        self.assertEqual(PLAN(state(TARGET), CONSUMER, None), [])

    def test_requires_exact_explicit_provider_replacement(self):
        for current, replace in [((DEFAULT,), None), ((TARGET, DEFAULT), DEFAULT), ((DEFAULT,), 'other:gpu-2404')]:
            with self.subTest(current=current, replace=replace), self.assertRaises(ValueError):
                PLAN(state(*current), CONSUMER, replace)
        self.assertEqual(PLAN(state(DEFAULT), CONSUMER, DEFAULT),
                         [('disconnect', PLUG, DEFAULT), ('connect', PLUG, TARGET)])

    def test_preserves_existing_device_permissions_and_content_abi(self):
        for snapshot in (state(opengl=False), state(target='$SNAP/gpu-2604')):
            with self.assertRaises(ValueError):
                PLAN(snapshot, CONSUMER, None)
        missing = state()
        missing['slots'] = []
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            PLAN(missing, CONSUMER, None)

    def test_switch_confirms_final_provider(self):
        commands = PLAN(state(DEFAULT), CONSUMER, DEFAULT)
        calls = []
        snapshots = iter([state(), state(TARGET)])
        with patch.dict(APPLY.__globals__, snapd_json=lambda path: next(snapshots),
                        snap_command=lambda *args: calls.append(args)):
            APPLY(CONSUMER, commands)
        self.assertEqual(calls, commands)

    def test_connect_failure_restores_previous_provider(self):
        commands = PLAN(state(DEFAULT), CONSUMER, DEFAULT)
        calls = []

        def snap(action, plug, slot):
            calls.append((action, plug, slot))
            if action == 'connect' and slot == TARGET:
                raise subprocess.CalledProcessError(1, 'snap connect')

        with patch.dict(APPLY.__globals__, snapd_json=lambda path: state(), snap_command=snap):
            with self.assertRaises(subprocess.CalledProcessError):
                APPLY(CONSUMER, commands)
        self.assertEqual(calls, commands + [('connect', PLUG, DEFAULT)])

    def test_leaves_concurrently_connected_provider_alone(self):
        commands = PLAN(state(DEFAULT), CONSUMER, DEFAULT)
        calls = []
        with patch.dict(APPLY.__globals__, snapd_json=lambda path: state('external:gpu-2404'),
                        snap_command=lambda *args: calls.append(args)):
            with self.assertRaisesRegex(RuntimeError, 'acquired a provider'):
                APPLY(CONSUMER, commands)
        self.assertEqual(calls, [('disconnect', PLUG, DEFAULT)])


if __name__ == '__main__':
    unittest.main()
