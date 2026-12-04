"""Deterministic case families; no runtime AI or external services."""
import itertools
import math
from statistics import median


def python_case(r, q):
    a=r.sample(range(11,100),8); k=r.randint(2,7); mode=r.randrange(6)
    rules=[('x % 2 == 0','x // 2 + i','x + k'),('x % 3 == 0','x // 3 + i','x - k'),('i % 2 == 0','x + k','x // 2'),('x >= 50','x - k*i','x + i'),('x % k == 0','x // k + i','x - i'),('i < k','x + i','x // 2 + k')]
    cond,yes,no=rules[mode]
    code=f'a = {a}\nk = {k}\nb = []\nfor i, x in enumerate(a):\n    if {cond}:\n        b.append({yes})\n    else:\n        b.append({no})\nprint(b)'
    # Only execute fixed, internally authored expressions with generated integers.
    def run(k):
        return [eval(yes if eval(cond,{},dict(i=i,x=x,k=k)) else no,{},dict(i=i,x=x,k=k)) for i,x in enumerate(a)]
    b=run(k)
    return dict(context='Trace the navigator program exactly. Indices start at zero. For the last question rerun from the original input with k increased by 1.',code=code,questions=[q('p1','What is b[0]?',b[0]),q('p2','What is sum(b)?',sum(b)),q('p3','How many entries in b are strictly greater than 40?',sum(x>40 for x in b)),q('p4',f'What is the sum of b if k is changed from {k} to {k+1}?',sum(run(k+1)))])


def stats_case(r,q):
    expected=r.sample(range(40,101),6); actual=[x+r.randint(-20,15) for x in expected]; mode=r.randrange(6)
    lines='\n'.join(f'Voyage {i+1}: expected {e}, delivered {a}' for i,(e,a) in enumerate(zip(expected,actual)))
    delta=[a-e for e,a in zip(expected,actual)]
    extras=[('Range of delivered quantities?',max(actual)-min(actual)),('Median signed difference (delivered minus expected)?',median(delta)),('Total positive shortfall (ignore voyages exceeding target)?',sum(max(0,-d) for d in delta)),('Mean delivery after excluding the largest and smallest deliveries?',round(sum(sorted(actual)[1:-1])/4,2)),('How many voyages delivered at least 90% of target?',sum(a*10>=e*9 for e,a in zip(expected,actual))),('Mean absolute difference between expected and delivered?',round(sum(abs(d) for d in delta)/6,2))]
    prompt,answer=extras[mode]
    return dict(context='Audit six voyages. Round non-integer answers to two decimal places.\n'+lines,data=[dict(name=f'Voyage {i+1}',value=a) for i,a in enumerate(actual)],questions=[q('s1','Median delivered quantity?',median(actual)),q('s2','Total signed difference (delivered minus expected)?',sum(delta)),q('s3',prompt,answer),q('s4','Overall delivery efficiency (%) = 100 × total delivered / total expected?',round(100*sum(actual)/sum(expected),2))])


def debug_case(r,q):
    a=r.sample(range(10,90),7); k=r.randint(20,60); mode=r.randrange(6)
    # Each variant has two independent bugs, followed by numerical verification.
    variants=[('sum qualifying amounts','total = 1','range(len(a)-1)','total += x','x >= k','total = 0','range(len(a))',lambda x:x>=k,lambda x:x),('count qualifying amounts','total = 2','range(1,len(a))','total += 1','x < k','total = 0','range(len(a))',lambda x:x<k,lambda x:1),('sum twice each qualifying amount','total = -1','range(len(a)-1)','total += 2*x','x > k','total = 0','range(len(a))',lambda x:x>k,lambda x:2*x),('sum qualifying amounts after subtracting k','total = 5','range(1,len(a))','total += x-k','x >= k','total = 0','range(len(a))',lambda x:x>=k,lambda x:x-k),('count even amounts','total = 3','range(len(a)-1)','total += 1','x % 2 == 0','total = 0','range(len(a))',lambda x:x%2==0,lambda x:1),('sum squares of qualifying amounts','total = -2','range(1,len(a))','total += x*x','x <= k','total = 0','range(len(a))',lambda x:x<=k,lambda x:x*x)]
    goal,init,loop,op,cond,goodinit,goodloop,pred,val=variants[mode]
    code=f'a = {a}\nk = {k}\n{init}\nfor i in {loop}:\n    x = a[i]\n    if {cond}:\n        {op}\nprint(total)'
    def choices(id,prompt,good,bad):
        opts=[good]+bad;r.shuffle(opts);return q(id,prompt,good,opts,'choice')
    indices=range(len(a)-1) if 'len(a)-1' in loop else range(1,len(a))
    broken=int(init.split('=')[1])+sum(val(a[i]) for i in indices if pred(a[i]))
    return dict(context=f'The controller must {goal}, examining every item exactly once and starting from zero. Repair both bugs; all other lines are correct.',code=code,questions=[choices('d1','Which initialization is correct?',goodinit,[init,'total = []','total = k']),choices('d2','Which range visits every item exactly once?',goodloop,[loop,'range(len(a)+1)','range(1,len(a)+1)']),q('d3','What does the original buggy program print?',broken),q('d4','What does the fully repaired program print?',sum(val(x) for x in a if pred(x)))])


def business_case(r,q):
    names=r.sample(['Spices','Silk','Pearls','Copper','Rope','Teak','Lanterns','Compass','Salt'],3)
    rows=[]
    for n in names:
        cost=r.randrange(20,61,5); price=cost+r.randrange(20,61,5); units=r.randint(15,45); discount=r.choice([5,10,15,20]); fixed=r.randint(80,300)
        # Money in paise for exact arithmetic.
        margin=price*(100-discount)-cost*100; profit=margin*units-fixed*100
        rows.append((n,cost,price,units,discount,fixed,margin,profit))
    if len({x[7] for x in rows})!=3:return business_case(r,q)
    target=r.choice(rows); n,c,p,u,d,f,m,profit=target; best=max(rows,key=lambda x:x[7]); mode=r.randrange(6)
    extras=[('Total discounted revenue',p*(100-d)*u/100),('Total cost including sailing',c*u+f),('Discount amount per unit',p*d/100),('Contribution per unit after discount',m/100),('Total variable buying cost',c*u),('Net profit if exactly two additional units sell', (profit+2*m)/100)]
    label,ans=extras[mode]; opts=names[:];r.shuffle(opts)
    lines='\n'.join(f'{n}: buy ₹{c}, list price ₹{p}, units {u}, discount {d}%, fixed sailing ₹{f}' for n,c,p,u,d,f,_,_ in rows)
    return dict(context='All listed units sell at the discounted selling price. Ignore taxes. Buying cost is per unit, sailing cost is fixed. Round money to two decimal places.\n'+lines,questions=[q('b1',f'{label} for {n} (₹)?',ans),q('b2',f'Net profit for {n} (₹)?',profit/100),q('b3','Which product has the highest net profit?',best[0],opts,'choice'),q('b4',f'Minimum whole units of {n} needed to break even at its discounted price?',math.ceil(f*100/m))])


def logic_case(r,q):
    relics=r.sample(['Compass','Crown','Anchor','Lantern','Ruby','Scroll','Pearl','Sabre','Map','Coin','Ring','Key'],5)
    actual=tuple(relics); candidates=list(itertools.permutations(relics)); clues=[]; pool=[]
    for a,b in itertools.combinations(relics,2):
        i,j=actual.index(a),actual.index(b)
        pool.append((f'{a} is west of {b}.',lambda s,a=a,b=b:s.index(a)<s.index(b)))
        pool.append((f'Exactly {j-i-1} doors separate {a} and {b}.',lambda s,a=a,b=b,d=j-i:abs(s.index(a)-s.index(b))==d))
    r.shuffle(pool)
    for text,fn in pool:
        subset=[s for s in candidates if fn(s)]
        if 0<len(subset)<len(candidates):clues.append(text);candidates=subset
        if len(candidates)==1:break
    assert candidates==[actual]
    positions=r.sample(range(5),4); opts=relics[:];r.shuffle(opts)
    return dict(context='Five relics, five doors numbered 1–5 from west to east. Each relic appears exactly once. Relics: '+', '.join(sorted(relics))+'\n'+'\n'.join('• '+x for x in clues),questions=[q('l'+str(i+1),f'Which relic is behind door {p+1}?',actual[p],opts,'choice') for i,p in enumerate(positions)])

GENERATORS=[python_case,stats_case,debug_case,business_case,logic_case]
