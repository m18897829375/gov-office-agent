import re,sys,urllib.request,html
sys.stdout.reconfigure(encoding="utf-8")
U="http://www.daiyue.gov.cn/col/col267174/index.html?number=TAB51010501"
raw=urllib.request.urlopen(urllib.request.Request(U,headers={"User-Agent":"Mozilla/5.0"}),timeout=30).read().decode("utf-8","ignore")
i=raw.find("jpage")
print("--- jpage init ---")
print(re.sub(r"\s+"," ",raw[i-200:i+700]))
print("\n--- dataproxy full ---")
for m in re.findall(r"[\"\x27]([^\"\x27]*dataproxy\.jsp[^\"\x27]*)[\"\x27]", raw):
    print(m)
