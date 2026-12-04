"""Tournament question families. All answers computed server-side."""
import math, statistics, itertools, random
from fractions import Fraction
LANGUAGES=('c','java','python','pseudo')
LEVELS=['easy']*3+['moderate']*5+['hard']*2

def generate(stage,r,language):
    questions=[]
    def add(prompt,answer,identity,code=None,options=None):
        i=len(questions); item=dict(id=f'q{i+1}',prompt=prompt,answer=str(answer),marks=5,kind='choice' if options else 'number',difficulty=LEVELS[i],identity=[stage,i,identity]);
        if code:item['code']=code
        if options:
            item['options']=list(map(str,options));r.shuffle(item['options'])
        questions.append(item)
    def render(a,k,mode,bug=None):
        # Common nonnegative integer inputs; no language-specific division surprises.
        expressions=['x + k','x * k','x - k','x % k','x / k','x + i','x * (i + 1)','x + k * i','x * x','x + (i % k)']
        e=expressions[mode]; cond=['x >= k','x % 2 == 0','i % 2 == 0','x % k == 0','x > k','i < k','x % 3 == 0','x <= k','x >= k','i % 2 == 1'][mode]
        init=1 if bug=='init' else 0; start=1 if bug=='start' else 0; end=len(a)-1 if bug=='end' else len(a)
        def run(fixed=False):
            total=0 if fixed else init
            for i in range(0 if fixed else start,len(a) if fixed else end):
                x=a[i]; scope=dict(x=x,k=k,i=i)
                if eval(cond,{'__builtins__':{}},scope):
                    val=eval(e.replace(' / ',' // '),{'__builtins__':{}},scope)
                    total=val if bug=='replace' and not fixed else total+val
            return total
        op='=' if bug=='replace' else '+='
        if language=='python':code=f'a = {a}\nk = {k}\ntotal = {init}\nfor i in range({start}, {end}):\n    x = a[i]\n    if {cond}:\n        total {op} {e.replace(" / "," // ")}\nprint(total)'
        elif language in ('c','java'):
            decl='int a[]' if language=='c' else 'int[] a'; out='printf("%d", total);' if language=='c' else 'System.out.println(total);'
            code=f'{decl} = {{{", ".join(map(str,a))}}};\nint k = {k}, total = {init};\nfor (int i = {start}; i < {end}; i++) {{\n    int x = a[i];\n    if ({cond}) total {op} {e};\n}}\n{out}'
        else:code=f'A = {a}\nk = {k}; total = {init}\nFOR i FROM {start} TO {end-1} INCLUSIVE\n    x = A[i]\n    IF {cond}\n        total {op} {e}\n    END IF\nEND FOR\nPRINT total'
        return code,run(),run(True)
    if stage in (0,2):
        for i in range(10):
            k=r.randint(2,9); a=r.sample(range(10,100),4 if i<3 else 6 if i<8 else 9)
            mode=i; bug=None if stage==0 else ['init','start','end','replace','start','end','replace','init','replace','end'][i]
            code,actual,fixed=render(a,k,mode,bug)
            if stage==0: prompt='What integer does this program print?' if i<8 else 'What integer does this program print? Trace every iteration.'; answer=actual
            else:
                goal='The intended program starts total at zero, visits every array element exactly once, and adds the displayed expression for each matching element.'
                if i<3: prompt=goal+' What integer should the repaired program print?';answer=fixed
                elif i<8: prompt=goal+' What integer does the buggy program actually print?';answer=actual
                else:prompt=goal+' By how much does the repaired output exceed the buggy output (repaired minus buggy)?';answer=fixed-actual
            add(prompt,answer,[a,k,mode,bug],code)
    elif stage==1:
        for i in range(10):
            a=r.sample(range(12,150),6); b=r.randint(2,9); n=len(a); desc=f'Shipment quantities: {a}.'
            tasks=[('Find the arithmetic mean.',sum(a)/n),('Find the median.',statistics.median(a)),('Find the range.',max(a)-min(a)),(f'Find the mean if an additional shipment of {b*10} arrives.',(sum(a)+b*10)/(n+1)),(f'What percentage of the total is the first shipment?',100*a[0]/sum(a)),(f'What is the weighted mean if the first shipment has weight {b} and all others weight 1?',(a[0]*b+sum(a[1:]))/(b+n-1)),(f'What is the probability (as a percentage) of selecting a shipment above {b*10} uniformly at random?',100*sum(x>b*10 for x in a)/n),('Find the mean after removing the largest and smallest values.',sum(sorted(a)[1:-1])/(n-2)),('Find population variance (divide by N).',statistics.pvariance(a)),('Find population standard deviation.',statistics.pstdev(a))]
            p,v=tasks[i];add(desc+' '+p+' Round to 2 decimal places.',round(v,2),[a,b if i in (3,5,6) else None])
    elif stage==3:
        for i in range(10):
            c=r.randint(20,70); p=c+r.randint(30,90); u=r.randint(15,80); d=r.choice([5,10,15,20]); f=r.randint(50,500); sp=Fraction(p*(100-d),100); m=sp-c; profit=m*u-f
            desc=f'Buy at ₹{c}/unit, list price ₹{p}/unit, sell {u} units, discount {d}% on list price, fixed cost ₹{f}. All units sell; ignore taxes.'
            tasks=[('Find total buying cost.',c*u),('Find revenue after discount.',sp*u),('Find discount per unit.',p-sp),('Find net profit.',profit),('Find minimum whole units for break-even.',math.ceil(f/m)),('Find net profit margin as % of discounted revenue.',100*profit/(sp*u)),('Find ROI as % of total buying and fixed cost.',100*profit/(c*u+f)),('Find contribution per unit after discount.',m),(f'Find net profit if units sold increase by 20% (allow fractional forecast units).',m*u*Fraction(6,5)-f),(f'Find maximum fixed cost that still gives a 15% net profit margin on revenue.',m*u-Fraction(15,100)*sp*u)]
            pmt,v=tasks[i];add(desc+' '+pmt+' Round to 2 decimal places.',round(float(v),2),[c,p,u,d,f])
    else:
        for i in range(10):
            a=r.randint(3,90); b=r.randint(2,12); c=r.randint(2,9)
            if i<3:
                seq=[a+b*j+(c*j*j if i==2 else 0) for j in range(6)] if i!=1 else [a*b**j for j in range(5)]
                add(f'Continue the sequence using the simplest constant '+('ratio' if i==1 else 'second difference' if i==2 else 'difference')+f' rule: {seq[:-1]}. Next term?',seq[-1],seq[:-1])
            elif i<6:
                x=a+b; y=a-c; add(f'A crew walks {a} m east, {b} m east, then {c} m west and {y if y>0 else 1} m north. What is the '+['net east displacement','total distance walked','Manhattan distance from start'][i-3]+' (m)?',[x-c,a+b+c+max(y,1),abs(x-c)+max(y,1)][i-3],[a,b,c,max(y,1)])
            else:
                n=5 if i<8 else 6; names=r.sample(['Compass','Crown','Anchor','Lantern','Ruby','Scroll','Pearl','Sabre','Map','Coin','Ring','Key','Bell','Gem','Flag','Shell'],n); candidates=list(itertools.permutations(names)); clues=[]; pool=[]
                for j,k in itertools.combinations(range(n),2):
                    x,y=names[j],names[k];pool.extend([(f'{x} is west of {y}',lambda s,x=x,y=y:s.index(x)<s.index(y)),(f'{x} and {y} are {k-j} positions apart',lambda s,x=x,y=y,d=k-j:abs(s.index(x)-s.index(y))==d)])
                r.shuffle(pool)
                for text,fn in pool:
                    sub=[s for s in candidates if fn(s)]
                    if 0<len(sub)<len(candidates):clues.append(text);candidates=sub
                    if len(candidates)==1:break
                assert candidates==[tuple(names)]
                pos=r.randrange(n);add(f'{n} doors numbered west to east; each relic appears once: '+', '.join(sorted(names))+'. Clues: '+'; '.join(clues)+f'. Which relic is at door {pos+1}?',names[pos],[sorted(names),sorted(clues),pos],options=names)
    return dict(context='Ten independent investigations. Use the evidence in each question. All indices start at zero; integer division truncates toward zero; MOD or % is remainder. For pseudocode, += means add to the accumulator. Round decimal answers as instructed.',questions=questions,language=language)
