"""Server-only, reproducible case study generator and deterministic graders.
All templates are parameterized. Per-team allocation and fingerprint uniqueness
are enforced in app.py. NEVER import this module into the frontend.
"""
import hashlib
import itertools
import json
import random
import advanced_cases
import tournament
from statistics import median

SCENES = [
    dict(title="Navigator's Cipher", person="Navigator Cipher", icon="🧭", place="The Navigator's Cabin", quote="Coordinates lie, but good code never does. Trace the voyage, sailor!", theme="cabin"),
    dict(title="The Stolen Ledger", person="Lady Median", icon="📜", place="The Treasure Chamber", quote="Someone has altered my ledgers. Follow the data, not the rumors.", theme="ledger"),
    dict(title="Repair the Black Pearl", person="Engineer Patch", icon="⚙️", place="The Engine Room", quote="Repair the faulty controllers before the gears jam!", theme="engine"),
    dict(title="Goldbeard's Trade War", person="Merchant Goldbeard", icon="⚖️", place="The Pirate Marketplace", quote="Revenue is vanity. Profit keeps a crew sailing. Choose wisely.", theme="market"),
    dict(title="The Ghost's Last Trial", person="Captain Null", icon="👻", place="The Cursed Logic Cave", quote="Five relics, five doors, and one arrangement that breaks the curse.", theme="cave"),
]


def q(id, text, answer, options=None, kind="number"):
    result = dict(id=id, prompt=text, marks=5, kind=kind, answer=str(answer))
    if options: result["options"] = [str(o) for o in options]
    return result


def pick(r, correct, wrong):
    opts = [str(correct)] + [str(v) for v in wrong if str(v) != str(correct)]
    opts = list(dict.fromkeys(opts))
    while len(opts) < 4: opts.append('No valid correction ' + str(len(opts)))
    r.shuffle(opts)
    return opts[:4] if str(correct) in opts[:4] else r.sample([str(correct)] + opts[1:4], 4)


def python_case(r):
    modes = ["fog-bound islands", "captured cargo logs", "smuggler supply manifests", "storm damage reports", "harbor checkpoint records"]
    mode = r.choice(modes)
    values = [r.randrange(18, 71, 2) for _ in range(6)]
    loss, threshold = r.randint(2, 7), r.randint(22, 30)
    result = [n - loss for i, n in enumerate(values) if i % 2 == 0 and n >= threshold]
    if len(result) < 2: return python_case(r)
    nums = ', '.join(map(str, values))
    code = f'''crates = [{nums}]
loss = {loss}
selected = []
for index, amount in enumerate(crates):
    if index % 2 == 0 and amount >= {threshold}:
        selected.append(amount - loss)
checksum = sum(selected) + 2 * len(selected)
print(selected, checksum)'''
    scenario = f"The captain's {mode} are encrypted. Only crates in even-indexed positions (starting from zero) with at least {threshold} units survive screening. Each surviving crate loses {loss} units in transit. Read the program and recover the route log."
    return dict(scene=0, context=scenario, code=code, questions=[
        q('p1','How many crates remain in selected?',len(result)),
        q('p2','What is the FIRST value of selected?',result[0]),
        q('p3','What is the SUM of selected?',sum(result)),
        q('p4','What checksum is printed?',sum(result)+2*len(result))])


def stats_case(r):
    ports = r.choice(["Skull Cove", "Kraken Reach", "Coral Bay", "Blackwater Pier", "Moonrock Island"])
    base = r.randint(6,22)
    vals = [base + x for x in [0,2,4,6,8,10]]
    r.shuffle(vals)
    exceptional = max(vals) + r.choice([24,30,36])
    dataset = vals + [exceptional]
    r.shuffle(dataset)
    mean_regular = sum(vals)/len(vals)
    all_med = median(dataset)
    p_high = sum(v > base + 7 for v in dataset)
    range_val = max(dataset) - min(dataset)
    return dict(scene=1,context=f"Seven captains reported gold shipments arriving at {ports}. One unusually large shipment may distort the average. The audit ledger lists: {', '.join(map(str,dataset))} crates. Use these actual observations, not assumptions.", data=[dict(name=f"Voyage {i+1}",value=n) for i,n in enumerate(dataset)],questions=[
        q('s1','Median of ALL seven shipments?',all_med),
        q('s2','Mean after removing the single largest shipment? (One decimal permitted)',round(mean_regular,1)),
        q('s3',f'How many shipments are strictly greater than {base+7} crates?',p_high),
        q('s4','Range (maximum minus minimum) of all seven shipments?',range_val)])


def debug_case(r):
    ports = r.choice(["windward supplies","gunpowder reserves","medicine crates","navigation lamps","freshwater barrels"])
    numbers = [r.randint(6,18) for _ in range(4)]
    maxload = r.randint(9,14)
    code = f'''loads = {numbers}
limit = {maxload}
total = 1
for i in range(len(loads) + 1):
    if loads[i] >= limit:
        total =+ loads[i]
print("Safe cargo: " + total)'''
    corrections = [
      ('The accumulator incorrectly starts at 1. What is the correct initialization?', 'total = 0', ['total = 1','total = []','total = -1']),
      ('The loop steps one index beyond the last cargo item. What is the safe loop?', 'range(len(loads))', ['range(len(loads) + 1)','range(len(loads) - 1)','range(1, len(loads) + 1)']),
      ('The += operator was accidentally reversed. What statement properly adds matching cargo?', 'total += loads[i]', ['total =+ loads[i]','total == loads[i]','total = loads[i]']),
      ('The report concatenates a string and an integer. Which output statement runs?', 'print("Safe cargo:", total)', ['print("Safe cargo: " + total)','print("Safe cargo:" total)','print(total = "Safe cargo")']),
    ]
    return dict(scene=2,context=f"Engineer Patch's controller is supposed to sum every {ports} shipment meeting the minimum limit of {maxload} units. Repair its four independent bugs. The code is intentionally broken; choose one correction for each diagnosed fault.",code=code,questions=[q('d'+str(i+1), prompt, good,pick(r,good,bad),'choice') for i,(prompt,good,bad) in enumerate(corrections)])


def business_case(r):
    products = r.sample(['Spices','Silk','Compass','Pearls','Rum barrels','Copper','Teakwood','Lanterns','Rope'],3)
    offers=[]
    for name in products:
        cost=r.randint(18,40); markup=r.randint(12,33); demand=r.randint(14,28); transport=r.randint(90,190)
        offers.append(dict(name=name,cost=cost,price=cost+markup,demand=demand,transport=transport,profit=markup*demand-transport))
    profits=[x['profit'] for x in offers]
    if len(set(profits))!=3 or min(profits)<=0:return business_case(r)
    best=max(offers,key=lambda x:x['profit'])
    target=r.choice(offers)
    best_gain=best['profit']-min(profits)
    # Break even units based on price, cost and transport; ceil via integer arithmetic
    units=(target['transport']+(target['price']-target['cost'])-1)//(target['price']-target['cost'])
    lines='\n'.join(f"{a['name']}: buy ₹{a['cost']}, sell ₹{a['price']}, expected {a['demand']} units, fixed sailing cost ₹{a['transport']}" for a in offers)
    return dict(scene=3,context=f"Merchant Goldbeard needs to pick ONE cargo line for a trading voyage. Ignore taxes; assume all forecast units sell and the listed sailing cost is fixed. Profit = (selling price − buying cost) × units sold − sailing cost.\n{lines}", data=[dict(name=x['name'],value=x['profit']) for x in offers], questions=[
        q('b1','Which cargo line has the highest FORECAST NET PROFIT?',best['name'],[x['name'] for x in offers],'choice'),
        q('b2',f"Forecast net profit (₹) from {target['name']}?",target['profit']),
        q('b3',f"Minimum whole units of {target['name']} needed to BREAK EVEN on its fixed sailing cost?",units),
        q('b4','Difference in ₹ between the highest and lowest forecast net profits?',best_gain)])


def logic_case(r):
    relics=r.sample(['Compass','Crown','Anchor','Lantern','Ruby','Scroll','Pearl','Sabre'],4)
    actual=tuple(relics)
    r.shuffle(relics)
    actual=tuple(relics)
    all_solutions=list(itertools.permutations(relics))
    possible_clues=[]
    for a in relics:
        pos=actual.index(a)
        if pos==0:possible_clues.append((f"{a} is at the westernmost door.",lambda s,a=a:s[0]==a))
        if pos==3:possible_clues.append((f"{a} is at the easternmost door.",lambda s,a=a:s[3]==a))
        if pos in (1,2):possible_clues.append((f"{a} is not at either end.",lambda s,a=a:s.index(a) not in (0,3)))
        for b in relics:
            if a==b:continue
            if actual.index(a)<actual.index(b):
                possible_clues.append((f"{a} lies west of {b}.",lambda s,a=a,b=b:s.index(a)<s.index(b)))
            if actual.index(b)==actual.index(a)+1:
                possible_clues.append((f"{b} is immediately east of {a}.",lambda s,a=a,b=b:s.index(b)==s.index(a)+1))
            if abs(actual.index(a)-actual.index(b))==2:
                possible_clues.append((f"Exactly one door separates {a} and {b}.",lambda s,a=a,b=b:abs(s.index(a)-s.index(b))==2))
    r.shuffle(possible_clues)
    candidates=all_solutions
    clues=[]
    for text,fn in possible_clues:
        subset=[s for s in candidates if fn(s)]
        if 0 < len(subset) < len(candidates):
            clues.append(text);candidates=subset
        if len(candidates)==1 and len(clues)>=3:break
    assert candidates==[actual],(clues,candidates,actual)
    return dict(scene=4,context="Captain Null placed four relics behind four doors from WEST to EAST. Only ONE arrangement satisfies all clues. Drag the ideas into place mentally, then identify each door's relic.\n"+'\n'.join(f'• {clue}' for clue in clues),questions=[q('l'+str(i+1),f"Which relic is behind door {i+1} (count from the WEST)?",actual[i],relics,'choice') for i in range(4)])

GENERATORS = [python_case, stats_case, debug_case, business_case, logic_case]

def generate(stage, seed, language="python"):
    case=tournament.generate(stage,random.Random(seed),language)
    case.update(version=3,stage=stage,title=SCENES[stage]['title'],sceneInfo=SCENES[stage])
    assert len(case['questions'])==10 and sum(q['marks'] for q in case['questions'])==50
    return case


def public_case(case):
    return {**{k:v for k,v in case.items() if k!='questions'},'questions':[{k:v for k,v in q.items() if k not in ('answer','identity')} for q in case['questions']]}


def fingerprint(case):
    return hashlib.sha256(json.dumps(public_case(case),sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def question_fingerprints(case):
    if case.get('version')==3:
        return [hashlib.sha256(json.dumps(x['identity'],sort_keys=True).encode()).hexdigest() for x in case['questions']]
    # Identity includes substantive shared evidence, not IDs, answer order or theme.
    evidence=case.get("code") or "\n".join(sorted(case["context"].splitlines()))
    return [hashlib.sha256(json.dumps([case["stage"],evidence,x["prompt"],sorted(x.get("options",[]))],ensure_ascii=False).encode()).hexdigest() for x in case["questions"]]


def mark(case, answers):
    score=0
    for q in case['questions']:
        got=str(answers.get(q['id'], '')).strip()
        expected=q['answer']
        if q['kind']=='number':
            try: correct=abs(float(got.replace(',',''))-float(expected)) <= (0.0051 if case.get("version",1)>=2 else 0.051)
            except (ValueError,OverflowError):correct=False
        else: correct=got==expected
        score+=q['marks'] if correct else 0
    return score
