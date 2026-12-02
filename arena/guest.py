"""Runs inside one disposable sandbox, NOT the trusted service."""
import ast
import builtins
import contextlib
import inspect
import json
import math
import random
import sys
from types import SimpleNamespace

class Sink:
    def write(self,s):
        return len(s)
    def flush(self):
        pass

SAFE = ('abs','all','any','bool','dict','enumerate','filter','float','frozenset','int','len','list',
        'map','max','min','pow','range','reversed','round','set','sorted','str','sum','tuple','zip',
        'Exception','ValueError','TypeError','isinstance','slice','print')
RANDOM = ('choice','choices','randint','randrange','random','sample','shuffle','uniform','getrandbits')

def immutable(value):
    return type(value) in (str,bytes,int,float,complex,bool,type(None)) or (
        isinstance(value,tuple) and all(map(immutable,value)))

def load(src):
    tree = ast.parse(src)
    for n in tree.body:
        if isinstance(n, ast.Assign):
            if not all(isinstance(t,ast.Name) for t in n.targets) or not immutable(ast.literal_eval(n.value)):
                raise ValueError('module constants must be immutable literals')
            continue
        if not isinstance(n, (ast.FunctionDef, ast.Import, ast.ImportFrom, ast.Expr)):
            raise ValueError('module statements must be imports, functions or a docstring')
        if isinstance(n,ast.Expr) and not (isinstance(n.value,ast.Constant) and isinstance(n.value.value,str)):
            raise ValueError('invalid module expression')
    for n in ast.walk(tree):
        if isinstance(n,(ast.Global,ast.Nonlocal,ast.ClassDef,ast.AsyncFunctionDef,ast.With)):
            raise ValueError('unsupported construct')
        if isinstance(n,ast.FunctionDef) and (n.decorator_list or n.args.defaults or any(v is not None for v in n.args.kw_defaults)):
            raise ValueError('decorators and defaults are not supported')
        if isinstance(n,(ast.Attribute,ast.Name)):
            value = n.attr if isinstance(n,ast.Attribute) else n.id
            if value.startswith('_'):
                raise ValueError('private attributes are not supported')
        if isinstance(n,ast.Import) and any(x.name not in ('math','random') for x in n.names):
            raise ValueError('unsupported import')
        if isinstance(n,ast.ImportFrom) and (n.level or n.module not in ('math','random') or any(
                x.name.startswith('_') or x.name=='*' or (n.module=='random' and x.name not in RANDOM) for x in n.names)):
            raise ValueError('unsupported import')
    return compile(tree,'strategy.py','exec')

def execute(code, args, seed):
    rnd = random.Random(seed)
    rng = SimpleNamespace(**{k:getattr(rnd,k) for k in RANDOM})
    maths = SimpleNamespace(**{k:getattr(math,k) for k in dir(math) if not k.startswith('_')})
    def use(module,*_args):
        if module=='math':
            return maths
        if module=='random':
            return rng
        raise ImportError()
    namespace={'__builtins__':{**{k:getattr(builtins,k) for k in SAFE},'__import__':use}}
    with contextlib.redirect_stdout(Sink()), contextlib.redirect_stderr(Sink()):
        exec(code,namespace)
        fn=namespace.get('strategy')
        if not callable(fn):
            raise ValueError('missing strategy')
        if args is None:
            inspect.signature(fn).bind(*([None]*9))
            return 'ready'
        def freeze(x):
            return tuple(freeze(v) for v in x) if isinstance(x,list) else x
        val=fn(*freeze(args))
    return val if type(val) is str and val in ('c','b') else 'invalid'

def main():
    try:
        code=load(json.loads(sys.stdin.buffer.readline(262144)))
        print(execute(code,None,0),flush=True)
    except BaseException:
        print('rejected',flush=True)
        return
    for line in sys.stdin.buffer:
        try:
            args,seed=json.loads(line)
            print(execute(code,args,seed),flush=True)
        except BaseException:
            print('exception',flush=True)

if __name__=='__main__':
    main()
