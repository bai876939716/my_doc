import sys,zipfile,posixpath as path,re,xml.etree.ElementTree as E
z=zipfile.ZipFile(sys.argv[1])
xml=lambda f:E.fromstring(z.read(f))
def links(f):
 return {n.get('Id'):path.normpath(path.join(path.dirname(f),n.get('Target'))).lstrip('/') for n in xml(path.join(path.dirname(f),'_rels',path.basename(f)+'.rels'))}
def content(f):
 return ' | '.join(''.join(t.text or '' for t in x.findall('.//{*}t')) for x in xml(f).findall('.//{*}p') if x.find('.//{*}t')!=None)
p='ppt/presentation.xml'
slides=[links(p)[list(s.attrib.values())[-1]] for s in xml(p).find('{*}sldIdLst')]
print(len(slides))
for i,f in enumerate(slides,1):
 a=content(f)
 refs=links(f)
 notes=' '.join(content(x) for x in refs.values() if 'notesSlides/' in x)
 imgs=[x.split('/')[-1] for x in refs.values() if 'media/' in x]
 print(i,','.join(imgs),a,notes)
