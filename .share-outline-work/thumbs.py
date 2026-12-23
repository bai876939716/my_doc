import sys,zipfile,io,re
from PIL import Image,ImageDraw
z=zipfile.ZipFile(sys.argv[1])
sources=[]
for x in z.namelist():
 m=re.search(r'ppt/media/image(\d+)\.(png|jpe?g)$',x)
 if not m: continue
 im=Image.open(io.BytesIO(z.read(x)))
 if max(im.size)>370 or int(m[1]) in (44,46,47,64,65,80,94,95,96,97,126):
  sources.append((int(m[1]),im))
sources.sort()
for start in range(0,len(sources),12):
 result=Image.new('RGB',(1350,4*285),'#ddd')
 draw=ImageDraw.Draw(result)
 for j,(n,im) in enumerate(sources[start:start+12]):
  w,h=im.size
  im.thumbnail((445,257))
  a,b=j%3*450,j//3*285
  draw.text((a,b),f'{n} {w}x{h}',fill='black',font_size=16)
  result.paste(im,(a,b+22))
 result.save('sheet%d.jpg'%start,quality=91)
print(len(sources))
