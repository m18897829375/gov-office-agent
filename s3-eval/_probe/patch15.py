p='S3-DATA-LANDSCAPE-2026-12-02.md'
s=open(p,encoding='utf-8').read()
old='| ② 参加人名单公告 | 参会名单（姓名 + 单位） | 福田 8 人、宝安 8 人 |'
new='| ② 参加人名单公告 | 参会名单（姓名 + 单位） | 福田 8 人、宝安 8 人（报告载明） |'
assert s.count(old)==1
s=s.replace(old,new)
open(p,'w',encoding='utf-8').write(s)
print('ok')
