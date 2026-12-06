import json,time,sys
from cell import root,save,now
from confirmation import cache,transition
from isolated import isolated
from decision import fixed
def main():
    while 'PUBLIC_SOURCE_COMPLETE' not in (root/'durable_verify.out').read_text('utf8',errors='replace'):
        time.sleep(5)
    for n in [5,20]:
        choice_file=root/f'cache-choice-{n}.json'
        while not choice_file.exists():time.sleep(5)
        conf=tuple(json.loads(choice_file.read_text('utf-8-sig')))
        cache(n,conf)
    conf=tuple(json.loads((root/'cache-choice-20.json').read_text('utf-8-sig')))
    transition(conf)
    print('CACHE_AND_CONTINUITY_COMPLETE',now(),flush=True)
if __name__=='__main__': main()
