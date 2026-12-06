"""Provisional course-compatibility policy, not a Python security sandbox.

Only an independently configured runsc boundary may execute submitted code.
These rules catch common accidental violations and standardize the usual RNG API;
they do not prove that a strategy is pure or deterministic.
"""
import ast
import builtins
import importlib
import random
from types import ModuleType

VERSION = 'arena-python-3'
MODULES = frozenset({
    '__future__', 'bisect', 'collections', 'dataclasses', 'decimal', 'fractions',
    'functools', 'heapq', 'itertools', 'math', 'operator', 'random', 're',
    'statistics', 'typing',
})
RANDOM_METHODS = {
    'seed', 'getstate', 'setstate', 'random', 'randbytes', 'randrange', 'randint',
    'getrandbits', 'choice', 'choices', 'shuffle', 'sample', 'uniform',
    'triangular', 'betavariate', 'binomialvariate', 'expovariate', 'gammavariate',
    'gauss', 'lognormvariate', 'normalvariate', 'vonmisesvariate',
    'paretovariate', 'weibullvariate',
}
BUILTINS = {k: v for k,v in vars(builtins).items() if k not in {
    '__import__', '__loader__', '__spec__', 'open', 'input', 'eval', 'exec',
    'compile', 'breakpoint', 'help', 'exit', 'quit', 'license', 'credits',
    'copyright',
}}

class PolicyError(ValueError):
    pass


def contains_mutable_literal(node):
    if isinstance(node, (ast.List, ast.ListComp, ast.Dict, ast.DictComp, ast.Set, ast.SetComp)):
        return True
    return isinstance(node, ast.Tuple) and any(contains_mutable_literal(e) for e in node.elts)


def load(source):
    """Compile ordinary Python after conservative, intentional course checks."""
    tree = ast.parse(source, 'strategy.py', mode='exec')
    # Module-level tables are recreated with the whole namespace for each
    # call. A dict/list literal here is not retained cross-call state.
    for node in ast.walk(tree):
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            raise PolicyError('global and nonlocal statements are not allowed')
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            if any(contains_mutable_literal(x) for x in (*node.args.defaults, *node.args.kw_defaults)):
                raise PolicyError('obvious mutable default')
        if isinstance(node, ast.Import) and any(x.name not in MODULES for x in node.names):
            raise PolicyError('module not in allowlist')
        if isinstance(node, ast.ImportFrom):
            if node.level or node.module not in MODULES:
                raise PolicyError('module not in allowlist')
            if node.module == 'random' and any(x.name == 'SystemRandom' for x in node.names):
                raise PolicyError('entropy RNG is not supported')
    return compile(tree, 'strategy.py', 'exec', dont_inherit=True)


def random_module(seed):
    allocator = random.Random(seed ^ 0x9E3779B97F4A7C15)
    class Random(random.Random):
        def seed(self, a=None, version=2):
            super().seed(allocator.getrandbits(128) if a is None else a, version)
    instance = Random(seed)
    facade = ModuleType('random')
    facade.Random = Random
    for name in RANDOM_METHODS:
        if hasattr(instance,name):
            setattr(facade,name,getattr(instance,name))
    facade.__all__ = sorted(k for k in vars(facade) if not k.startswith('_'))
    return facade


def importer(seed):
    """Give normal import/from-import behavior for allowed modules per decision."""
    seen = {}
    def use(name, globals=None, locals=None, fromlist=(), level=0):
        if level or name not in MODULES:
            raise ImportError('module not in course allowlist')
        if name not in seen:
            if name == 'random':
                seen[name] = random_module(seed)
            else:
                real = importlib.import_module(name)
                facade = ModuleType(name, real.__doc__)
                public = getattr(real,'__all__',None)
                if public is None:
                    public = [k for k,v in vars(real).items()
                              if not k.startswith('_') and not isinstance(v,ModuleType)]
                for member in public:
                    setattr(facade,member,getattr(real,member))
                facade.__all__ = list(public)
                seen[name] = facade
        return seen[name]
    return use
