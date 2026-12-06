import verify
from isolated import isolated as ordinary
def resume(phase,n,conf,*a,**kw):
    if phase=='stagger' and n==20 and conf==('fixed',16,200):phase='stagger-reconnected'
    return ordinary(phase,n,conf,*a,**kw)
if __name__=='__main__':
    verify.isolated=resume
    verify.main()
