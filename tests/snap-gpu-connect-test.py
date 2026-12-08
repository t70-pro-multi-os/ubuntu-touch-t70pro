#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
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
MAIN = CONNECTOR['main']
CONSUMER = 'viewer'
PLUG = 'viewer:gpu-2404'
DEFAULT = 'mesa-2404:gpu-2404'
TARGET = 't70-gpu-provider:gpu-2404'
CORE26_PLUG = 'viewer:gpu-2604'
CORE26_DEFAULT = 'mesa-2604:gpu-2604'
CORE26_TARGET = 't70-gpu-provider-2604:gpu-2604'


def state(*providers, target=None, opengl=True, base='core24'):
    provider = CORE26_TARGET if base == 'core26' else TARGET
    snap, interface = provider.split(':')
    return {
        'plugs': [
            {'snap': CONSUMER, 'plug': interface, 'interface': 'content',
             'attrs': {'content': interface, 'target': target if target is not None else f'$SNAP/{interface}'},
             'connections': [{'snap': entry.split(':')[0], 'slot': entry.split(':')[1]} for entry in providers]},
            {'snap': CONSUMER, 'plug': 'opengl', 'interface': 'opengl',
             'connections': [{'snap': 'core', 'slot': 'opengl'}] if opengl else []},
        ],
        'slots': [{'snap': snap, 'slot': interface, 'interface': 'content',
                   'attrs': {'content': interface}}],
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

    def test_core26_targets_only_the_matching_plug_and_slot(self):
        snapshot = state(base='core26', target='${SNAP}/gpu-2604')
        self.assertEqual(PLAN(snapshot, CONSUMER, None, 'core26'),
                         [('connect', CORE26_PLUG, CORE26_TARGET)])
        self.assertEqual(PLAN(state(CORE26_TARGET, base='core26'), CONSUMER, None, 'core26'), [])
        with self.assertRaisesRegex(ValueError, 'compatible gpu-2404'):
            PLAN(snapshot, CONSUMER, None)
        with self.assertRaisesRegex(ValueError, 'compatible gpu-2604'):
            PLAN(state(base='core26', target='$SNAP/gpu-2404'), CONSUMER, None, 'core26')
        with self.assertRaisesRegex(ValueError, 'no connected OpenGL'):
            PLAN(state(base='core26', opengl=False), CONSUMER, None, 'core26')
        snapshot['slots'] = state()['slots']
        with self.assertRaisesRegex(ValueError, 't70-gpu-provider-2604:gpu-2604 is unavailable'):
            PLAN(snapshot, CONSUMER, None, 'core26')

    def test_core26_requires_exact_old_provider(self):
        snapshot = state(CORE26_DEFAULT, base='core26')
        for replace in (None, DEFAULT, 'other:gpu-2604'):
            with self.subTest(replace=replace), self.assertRaises(ValueError):
                PLAN(snapshot, CONSUMER, replace, 'core26')
        self.assertEqual(PLAN(snapshot, CONSUMER, CORE26_DEFAULT, 'core26'),
                         [('disconnect', CORE26_PLUG, CORE26_DEFAULT),
                          ('connect', CORE26_PLUG, CORE26_TARGET)])

    def test_core26_connect_failure_only_restores_its_previous_provider(self):
        commands = PLAN(state(CORE26_DEFAULT, base='core26'), CONSUMER, CORE26_DEFAULT, 'core26')
        calls = []
        snapshot = state(base='core26')
        snapshot['plugs'].insert(0, state(DEFAULT)['plugs'][0])

        def snap(action, plug, slot):
            calls.append((action, plug, slot))
            if action == 'connect' and slot == CORE26_TARGET:
                raise subprocess.CalledProcessError(1, 'snap connect')

        with patch.dict(APPLY.__globals__, snapd_json=lambda path: snapshot, snap_command=snap):
            with self.assertRaises(subprocess.CalledProcessError):
                APPLY(CONSUMER, commands, 'core26')
        self.assertEqual(calls, commands + [('connect', CORE26_PLUG, CORE26_DEFAULT)])

    def test_core26_cli_preview_and_explicit_apply(self):
        args = ['snap-gpu-connect', CONSUMER, '--base', 'core26', '--replace', CORE26_DEFAULT]
        snapshot = state(CORE26_DEFAULT, base='core26')
        expected = [('disconnect', CORE26_PLUG, CORE26_DEFAULT), ('connect', CORE26_PLUG, CORE26_TARGET)]
        for apply in (False, True):
            calls = []
            with self.subTest(apply=apply), patch.object(sys, 'argv', args + (['--apply'] if apply else [])), \
                    patch.dict(MAIN.__globals__, snapd_json=lambda path: snapshot,
                               apply_connection=lambda *arguments: calls.append(arguments)), \
                    patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as check, \
                    redirect_stdout(StringIO()) as output:
                MAIN()
                self.assertEqual(output.getvalue().splitlines(), [' '.join(('snap', *row)) for row in expected])
                self.assertEqual(calls, [(CONSUMER, expected, 'core26')] if apply else [])
                if apply:
                    check.assert_called_once_with(['/usr/libexec/t70pro/gfx-mode', 'is', 'kms'])
                else:
                    check.assert_not_called()

    def test_core26_cli_rejects_core24_replacement_before_querying_snapd(self):
        args = ['snap-gpu-connect', CONSUMER, '--base', 'core26', '--replace', DEFAULT, '--apply']
        with patch.object(sys, 'argv', args), redirect_stderr(StringIO()) as output:
            with patch.dict(MAIN.__globals__, snapd_json=lambda path: self.fail('Unexpected snapd query')):
                with self.assertRaises(SystemExit) as stopped:
                    MAIN()
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn('expected the current provider Snap and gpu-2604 slot', output.getvalue())


if __name__ == '__main__':
    unittest.main()
