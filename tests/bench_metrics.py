"""Benchmark-only metrics; never used for routine arena evaluation."""
import math
import re
import subprocess
import time

_UNITS = {'B': 1, 'kB': 1000, 'KB': 1000, 'MB': 1000**2, 'GB': 1000**3, 'TB': 1000**4,
          'KiB': 1024, 'MiB': 1024**2, 'GiB': 1024**3, 'TiB': 1024**4}
_SIZE = re.compile(r'(\d+(?:\.\d+)?)\s*([kKMGT]?(?:i)?B)', re.ASCII)
_ID = re.compile(r'[a-f0-9]{64}')


def duration_ms(seconds):
    """Nearest-rank quantiles across successful cold starts, in milliseconds."""
    values = sorted(seconds)
    if not values:
        return dict(count=0,p50=None,p95=None,max=None)
    def pct(p):
        return round(1000*values[math.ceil(len(values)*p)-1],3)
    return dict(count=len(values),p50=pct(.50),p95=pct(.95),max=pct(1))


def size(raw):
    matched = _SIZE.fullmatch(raw.strip())
    if matched and matched[2] in _UNITS:
        amount = float(matched[1])*_UNITS[matched[2]]
        if math.isfinite(amount):
            return amount
    raise ValueError('invalid Docker memory size')


class DockerMemory:
    """Sample only running containers with this benchmark's unique scope label."""
    def __init__(self, scope, max_guests, interval=3.0, command=subprocess.run):
        if not re.fullmatch(r'benchmark-[a-f0-9]{32}',scope):
            raise ValueError('invalid benchmark scope')
        self.filter='label=io.strategy-arena.eval-scope='+scope
        self.max_guests=max_guests
        self.interval=interval
        self.command=command
        self.valid=self.complete=self.failed=self.idle=self.max_observed=0
        self.peak_total=self.peak_single=None

    def sample_once(self):
        try:
            listed=self.command(['docker','ps','--quiet','--no-trunc','--filter',self.filter],
                                text=True,capture_output=True,timeout=2,check=False)
            ids=set(listed.stdout.split())
            if listed.returncode or len(ids)>self.max_guests or not all(_ID.fullmatch(i) for i in ids):
                self.failed+=1
                return 'failed'
            if not ids:
                self.idle+=1
                return 'idle'
            # An empty ID list would collect stats for other users' containers.
            result=self.command(['docker','stats','--no-stream','--no-trunc','--format',
                                 '{{.ID}}\t{{.MemUsage}}',*sorted(ids)],
                                text=True,capture_output=True,timeout=3,check=False)
        except (OSError,UnicodeError,subprocess.SubprocessError):
            self.failed+=1
            return 'failed'
        observed={}
        for line in result.stdout.splitlines():
            container,sep,usage=line.partition('\t')
            if not sep or container not in ids:
                continue
            try:
                used,limit=map(size,usage.split('/',1))
                if limit>0:  # Docker can return 0B / 0B while a container exits.
                    observed[container]=used
            except ValueError:
                continue
        if not observed:
            self.failed+=1
            return 'failed'
        self.valid+=1
        if not result.returncode and len(observed)==len(ids):
            self.complete+=1
        self.max_observed=max(self.max_observed,len(observed))
        self.peak_total=max(self.peak_total or 0,sum(observed.values()))
        self.peak_single=max(self.peak_single or 0,max(observed.values()))
        return 'observed'

    def monitor(self, stop):
        while not stop.is_set():
            begin=time.monotonic()
            status=self.sample_once()
            # At start, allow small jobs to enter the first sample. Skip stats
            # entirely when no matching containers are running; back off errors.
            period=.25 if status=='idle' and not self.valid else self.interval
            stop.wait(max(.25,period-(time.monotonic()-begin)))

    def report(self):
        def mib(n):
            return round(n/1024**2,2) if n is not None else None
        return dict(source='docker-stats-cli',interval_seconds=self.interval,
                    valid_samples=self.valid,complete_samples=self.complete,
                    partial_samples=self.valid-self.complete,failed_samples=self.failed,idle_samples=self.idle,
                    max_guests_observed=self.max_observed,
                    sampled_peak_total_mib=mib(self.peak_total),sampled_peak_guest_mib=mib(self.peak_single))
