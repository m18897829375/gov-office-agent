import decision2
from isolated import isolated as standard
def after_outage(phase,n,conf,*args,**kwargs):
    if phase=='mix-pace' and n==20 and conf==('fixed',16,200):
        phase='mix-pace-tunnel-retest'
    return standard(phase,n,conf,*args,**kwargs)
if __name__=='__main__':
    decision2.isolated=after_outage
    decision2.main()
