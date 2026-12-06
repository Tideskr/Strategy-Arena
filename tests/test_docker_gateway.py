import os
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arena.sandbox import command


GATEWAY = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'deploy/strategy-arena-docker'))
IMAGE = 'sha256:' + 'a' * 64
NAME = 'arena-' + 'b' * 32
SCOPE = 'c' * 24


class DockerGateway(unittest.TestCase):
    def test_pinned_image_accepts_environment_file_quotes_and_spacing(self):
        pinned = GATEWAY['pinned_image']
        with TemporaryDirectory() as root, patch.dict(pinned.__globals__,{'RELEASE':Path(root)}):
            env = Path(root)/'release.env'
            for value in (IMAGE,f'"{IMAGE}"',f"'{IMAGE}'"):
                env.write_text(f'  ARENA_SANDBOX_IMAGE =  {value}  \n')
                self.assertEqual(pinned(),IMAGE)
            env.write_text('ARENA_SANDBOX_IMAGE=latest\n')
            with self.assertRaises(SystemExit):
                pinned()

    def test_only_exact_pinned_sandbox_command_reaches_docker(self):
        main = GATEWAY['main']
        with patch.dict(main.__globals__, {'pinned_image': lambda: IMAGE}), \
                patch.dict(os.environ, {'ARENA_SANDBOX_IMAGE': IMAGE}), \
                patch('os.execve') as launch:
            for scope in (None, SCOPE):
                args = command(NAME, False, scope)[1:]
                main(args)
                launch.assert_called_once_with('/usr/bin/docker', [*GATEWAY['DOCKER'], *args], GATEWAY['ENV'])
                launch.reset_mock()
            for args in ([*args, '--entrypoint=/bin/sh'], [*args[:-1], 'sha256:' + 'd' * 64],
                         ['--host=unix:///tmp/other.sock', *args], ['ps', '-aq'], ['rm', '-f', 'other']):
                with self.assertRaises(SystemExit):
                    main(args)
            launch.assert_not_called()

    def test_cleanup_requires_checked_guest_id(self):
        main = GATEWAY['main']
        container = b'd' * 64
        with patch('subprocess.run') as docker:
            docker.return_value = subprocess.CompletedProcess([], 0, container + b' other\n', b'')
            with self.assertRaises(SystemExit):
                main(['rm', '-f', NAME])
            docker.assert_called_once()
            docker.reset_mock()
            docker.side_effect = [subprocess.CompletedProcess([], 0, container + b' guest\n', b''),
                                  subprocess.CompletedProcess([], 0, b'', b'')]
            self.assertEqual(main(['rm', '-f', NAME]), 0)
            self.assertEqual(docker.call_args.args[0][-3:], ['rm', '-f', container.decode('ascii')])
