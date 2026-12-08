import random

def question(stage, seed, lang):
    r=random.Random(seed); a,b,c=r.sample(range(3,30),3); n=r.randint(4,12)
    def q(prompt,answer,options=None,code=None):
        if options: r.shuffle(options)
        return dict(prompt=prompt,answer=str(answer),options=options,code=code)
    if stage==0:
        # Same logical bug, equivalent languages; constants vary by team.
        mode=r.randrange(3); start=a; end=a+n
        if mode==0:
            bad='s = i'; good='s += i'; opts=[good,'s -= i','s += 1','s = 0']; goal=f'Find the sum of integers from {start} through {end}.'
        elif mode==1:
            bad='s += 1'; good='s += i'; opts=[good,'s = i','s -= i','s += 2']; goal=f'Find the sum of integers from {start} through {end}.'
        else:
            bad='s += i'; good='s += 1'; opts=[good,'s = i','s -= i','s += 2']; goal=f'Count the integers from {start} through {end}.'
        code={'python':f's = 0\nfor i in range({start}, {end+1}):\n    {bad}\nprint(s)', 'c':f'int s = 0;\nfor (int i = {start}; i <= {end}; i++) {{\n    {bad};\n}}\nprintf("%d", s);','java':f'int s = 0;\nfor (int i = {start}; i <= {end}; i++) {{\n    {bad};\n}}\nSystem.out.println(s);','pseudo':f's = 0\nFOR i FROM {start} TO {end} INCLUSIVE\n    {bad}\nEND FOR\nPRINT s'}[lang]
        return q(goal+' Choose the replacement for the line inside the loop.',good,opts,code)
    if stage==1:
        mode=r.randrange(4)
        if mode==0:
            cost=20*a; pct=r.choice([10,15,20,25]);return q(f'A chest costs {cost} coins. It is sold at {pct}% profit. Find the selling price in coins.',cost*(100+pct)//100)
        if mode==1:
            return q(f'A mixture contains {a*n} litres of water and {b*n} litres of juice. How many litres of the smaller component must be added to make them equal?',abs(a-b)*n)
        if mode==2:return q(f'Three cargo loads weigh {a*3}, {b*3}, and {c*3} kg. Find their average weight in kg.',a+b+c)
        return q(f'A ship travels {a*n} km at {a} km/h and then {b*n} km at {b} km/h. Find the total travel time in hours.',2*n)
    if stage==2:
        vals=[a,b,c,n]; arr=', '.join(map(str,vals)); ans=sum(x if x%2==0 else -x for x in vals)
        code={'python':f'a = [{arr}]\ns = 0\nfor x in a:\n    if x % 2 == 0:\n        s += x\n    else:\n        s -= x\nprint(s)', 'c':f'int a[] = {{{arr}}};\nint s = 0;\nfor (int i = 0; i < 4; i++) {{\n    if (a[i] % 2 == 0) s += a[i];\n    else s -= a[i];\n}}\nprintf("%d", s);','java':f'int[] a = {{{arr}}};\nint s = 0;\nfor (int x : a) {{\n    if (x % 2 == 0) s += x;\n    else s -= x;\n}}\nSystem.out.println(s);','pseudo':f'A = [{arr}]\ns = 0\nFOR EACH x IN A\n    IF x MOD 2 = 0 THEN s = s + x\n    ELSE s = s - x\nEND FOR\nPRINT s'}[lang]
        return q('What integer is printed?',ans,code=code)
    if stage==3:
        word=''.join(r.choice('ABCDEFGHIJKLMNOPQRSTUVWXYZ') for _ in range(5)); shift=r.randint(1,9); enc=''.join(chr((ord(x)-65+shift)%26+65) for x in word)
        return q(f'Each letter was shifted forward {shift} places in the alphabet, wrapping Z to A. Decode {enc}. Enter the five original letters.',word)
    # Arithmetic sequence with second differences, single well-defined rule.
    step=r.randint(2,12); inc=r.randint(1,9); nums=[a];
    for i in range(4): nums.append(nums[-1]+step+i*inc)
    return q(f'The gaps between successive numbers increase by a constant amount. Find the next number: {", ".join(map(str,nums))}, ?',nums[-1]+step+4*inc)
