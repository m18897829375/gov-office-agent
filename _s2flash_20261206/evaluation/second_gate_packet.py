"""Build an anonymous second-gate packet when the five planned waves are complete."""
from argparse import ArgumentParser,Namespace
from pathlib import Path
import review

def build(args):
    expected=review.read(review.SEALED/"waves.json")
    casesets=expected["five"]+expected["twenty"]
    rows=[]
    for path,ids in zip(args.waves,casesets,strict=True):
        reg=review.read(path/"registered.json")
        assert reg["source"]=="546aa70a7c688c384e0eaa5ebf24199efb9d841392e837f2e53f9522a522a23a"
        assert reg["cases"]==review.read(path/"launch.json")["cases"]==ids
        assert review.read(path/"end.json")["admitted"]==len(ids) and (path/"cases/binding.json").is_file()
        rows.append(dict(path=str(path.resolve()),cases=ids,load=len(ids),label=args.label))
    idx=review.HERE/(args.label+"-new-index.json")
    if idx.exists():assert review.read(idx)==rows
    else:review.write(idx,rows)
    review.pack(Namespace(old=False,index=idx,dest=review.HERE/(args.label+"-new-mixed")))

if __name__=="__main__":
    parser=ArgumentParser();parser.add_argument("label",choices=["flash-release","qwen-release"])
    parser.add_argument("waves",type=Path,nargs=5)
    build(parser.parse_args())
