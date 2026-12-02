import subprocess
import unittest
from unittest.mock import Mock

from tests.bench_metrics import DockerMemory, duration_ms, size

SCOPE='benchmark-'+'d'*32
A='a'*64
B='b'*64
OTHER='c'*64


def completed(stdout,code=0):
    return subprocess.CompletedProcess([],code,stdout,'')


class BenchMetrics(unittest.TestCase):
    def test_nearest_rank_and_no_cold_starts(self):
        self.assertEqual(duration_ms([]),dict(count=0,p50=None,p95=None,max=None))
        self.assertEqual(duration_ms([.003,.001,.002,.004]),dict(count=4,p50=2.0,p95=4.0,max=4.0))

    def test_docker_memory_units(self):
        self.assertEqual(size('1.5 MiB'),1.5*1024**2)
        self.assertEqual(size('2.5GiB'),2.5*1024**3)
        self.assertEqual(size('999 kB'),999000)
        with self.assertRaises(ValueError):
            size('N/A')

    def test_empty_scope_does_not_collect_all_container_stats(self):
        command=Mock(return_value=completed(''))
        sample=DockerMemory(SCOPE,2,command=command)
        self.assertEqual(sample.sample_once(),'idle')
        self.assertEqual(command.call_count,1)
        self.assertIn('label=io.strategy-arena.eval-scope='+SCOPE,command.call_args.args[0])
        self.assertEqual(sample.report()['idle_samples'],1)
        self.assertIsNone(sample.report()['sampled_peak_total_mib'])

    def test_rejects_out_of_bound_id_list_without_any_stats(self):
        for listing in [A+'\n'+B+'\n'+OTHER+'\n','not-an-id\n']:
            with self.subTest(listing=listing):
                command=Mock(return_value=completed(listing))
                sample=DockerMemory(SCOPE,2,command=command)
                self.assertEqual(sample.sample_once(),'failed')
                self.assertEqual(command.call_count,1)
                self.assertEqual(sample.report()['failed_samples'],1)

    def test_scope_aggregate_and_partial_samples(self):
        listed=completed(f'{A}\n{B}\n')
        complete=completed(f'{A}\t16MiB / 96MiB\n{B}\t24MiB / 96MiB\n{OTHER}\t999MiB / 1GiB\n')
        partial=completed(f'{A}\t41MiB / 96MiB\n{B}\t0B / 0B\n',1)
        command=Mock(side_effect=[listed,complete,listed,partial])
        sample=DockerMemory(SCOPE,2,command=command)
        self.assertEqual(sample.sample_once(),'observed')
        self.assertEqual(sample.sample_once(),'observed')
        self.assertEqual(command.call_args_list[1].args[0][-2:],[A,B])
        actual=sample.report()
        self.assertEqual(actual['valid_samples'],2)
        self.assertEqual(actual['complete_samples'],1)
        self.assertEqual(actual['partial_samples'],1)
        self.assertEqual(actual['max_guests_observed'],2)
        self.assertEqual(actual['sampled_peak_total_mib'],41)
        self.assertEqual(actual['sampled_peak_guest_mib'],41)

    def test_command_failure_does_not_report_zero_memory(self):
        command=Mock(side_effect=subprocess.TimeoutExpired('docker',2))
        sample=DockerMemory(SCOPE,3,command=command)
        self.assertEqual(sample.sample_once(),'failed')
        self.assertEqual(sample.report()['failed_samples'],1)
        self.assertIsNone(sample.report()['sampled_peak_guest_mib'])
