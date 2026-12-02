"""Decision guest. Production runs only inside the independently managed runsc sandbox."""
import contextlib
import decimal
import inspect
import json
import sys
from types import ModuleType

from arena.course_policy import BUILTINS, PolicyError, VERSION, importer, load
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


def execute(code, args, seed):
    """Fresh strategy globals and random stream per decision."""
    module = ModuleType(_MODULE)
    namespace = vars(module)
    namespace['__builtins__'] = {**BUILTINS, '__import__':importer(seed)}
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
        code = load(json.loads(raw))
    except (PolicyError,SyntaxError):
        print('policy',flush=True)
        return
    except BaseException:
        print('rejected',flush=True)
        return
    try:
        execute(code,None,0)  # verify the callable signature
        print(PRODUCTION_HANDSHAKE if production else HANDSHAKE,flush=True)
    except BaseException:
        print('rejected',flush=True)
        return
    for line in sys.stdin.buffer:
        try:
            args,seed = json.loads(line)
            print(execute(code,args,seed),flush=True)
        except BaseException:
            print('exception',flush=True)

if __name__ == '__main__':
    main(production=sys.argv[1:]==['--production-sandbox'])
