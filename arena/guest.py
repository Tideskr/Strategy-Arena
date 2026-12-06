"""Decision guest. Production runs only inside the independently managed runsc sandbox."""
import contextlib
import decimal
import inspect
import json
import random
import sys
from types import ModuleType

from arena.course_policy import BUILTINS, PolicyError, REFERENCE_ID, VERSION, importer, load
from arena.task_guard import VERSION as TASK_GUARD_VERSION, apply as apply_task_guard

HANDSHAKE = 'ready:' + VERSION
PRODUCTION_HANDSHAKE = HANDSHAKE + ':' + TASK_GUARD_VERSION
_DECIMAL_BASE = decimal.getcontext().copy()
_MODULE = '_arena_submission'
_ABSENT = object()

class Sink:
    def write(self,s):
        return len(s)
    def flush(self):
        pass


def freeze(x):
    return tuple(freeze(v) for v in x) if isinstance(x,list) else x


def execute(code, args, seed, *, course=False, course_random=None):
    """Fresh strategy globals and random stream per decision."""
    module = ModuleType(_MODULE)
    namespace = vars(module)
    namespace['__builtins__'] = {**BUILTINS, '__import__':importer(seed, course=course, course_random=course_random)}
    prior = sys.modules.get(_MODULE, _ABSENT)
    sys.modules[_MODULE] = module
    try:
        with (contextlib.redirect_stdout(Sink()), contextlib.redirect_stderr(Sink()),
              decimal.localcontext(_DECIMAL_BASE)):
            exec(code,namespace)
            fn = namespace.get('strategy')
            if not callable(fn):
                raise ValueError('missing strategy')
            if args is None:
                inspect.signature(fn).bind(*([None]*9))
                return HANDSHAKE
            val = fn(*freeze(args))
        return val if type(val) is str and val in ('c','b') else 'invalid'
    finally:
        if prior is _ABSENT:
            sys.modules.pop(_MODULE,None)
        else:
            sys.modules[_MODULE] = prior


def main(production=False):
    raw=sys.stdin.buffer.readline(262144)
    if production:
        try:
            apply_task_guard()
        except (KeyError,OSError):
            print('guard_failed',flush=True)
            return
    try:
        request = json.loads(raw)
        course = isinstance(request, dict)
        code = load(request['source'] if course else request, course=course)
        streams = {}
        if course:
            for key, value in request['random'].items():
                if isinstance(value, int):
                    streams[key] = random.Random(value)
                else:
                    streams[key] = random.Random(0)
                    streams[key].setstate((value[0], tuple(value[1]), value[2]))
    except (PolicyError,SyntaxError):
        print('policy',flush=True)
        return
    except BaseException:
        print('rejected',flush=True)
        return
    try:
        execute(code, None, 0, course=course)  # verify the callable signature
        print(PRODUCTION_HANDSHAKE if production else HANDSHAKE,flush=True)
    except BaseException:
        print('rejected',flush=True)
        return
    for line in sys.stdin.buffer:
        try:
            args,seed = json.loads(line)
            stream = streams.get('reference' if REFERENCE_ID in (args[2], args[4]) else 'league') if streams else None
        except BaseException:
            print('exception',flush=True)
            continue
        state_before = None

        def use_random():
            nonlocal state_before
            state_before = stream.getstate()
            return stream

        try:
            result = execute(code,args,seed,course=course,course_random=use_random if stream is not None else None)
        except BaseException:
            result = 'exception'
        if state_before is not None and (state_after := stream.getstate()) != state_before:
            result = json.dumps([result, state_after], separators=(',',':'))
        print(result,flush=True)

if __name__ == '__main__':
    main(production=sys.argv[1:]==['--production-sandbox'])
