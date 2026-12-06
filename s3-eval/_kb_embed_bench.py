import time, statistics
from sentence_transformers import SentenceTransformer

texts = []
base = "区政府办公室关于印发常务会议议定事项落实工作规则的通知。各镇街、区直有关部门要按照职责分工抓好落实，牵头单位负责统筹协调，配合单位主动对接。"
for i in range(256):
    texts.append(base * 2)

t0 = time.time()
m = SentenceTransformer("BAAI/bge-small-zh-v1.5", device="cpu")
load = time.time() - t0
dim = m.get_sentence_embedding_dimension()

t1 = time.time()
m.encode(texts[:32], batch_size=32, normalize_embeddings=True)
warm = time.time() - t1

t2 = time.time()
v = m.encode(texts, batch_size=32, normalize_embeddings=True)
dt = time.time() - t2
print("dim:", dim)
print("load: %.1fs  warmup: %.1fs" % (load, warm))
print("encoded %d chunks in %.1fs -> %.1f chunks/s" % (len(texts), dt, len(texts) / dt))
print("est for 72k chunks: %.1f min" % (72000 / (len(texts) / dt) / 60))
print("est for 109k chunks: %.1f min" % (109000 / (len(texts) / dt) / 60))
print("vec bytes/chunk fp32:", v.shape[1] * 4)
