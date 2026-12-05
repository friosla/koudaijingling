#!/usr/bin/env python3
"""Build a localhost-only copy of the pinned original JAR without modifying the source."""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import os
import re
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED

work=Path(__file__).resolve().parents[1]
original=work.parent/'随手口袋.jar'
digest='7dddaaca43354863e7d749d1fde7860fa97a8eb3c236eaa1eda5333c99061f2a'
if hashlib.sha256(original.read_bytes()).hexdigest()!=digest:
    raise ValueError('Unexpected input JAR')
src=work/'patches/local'
bin_dir=Path(os.environ.get('JAVA_HOME',work/'工具/jdk17'))/'bin'
java=bin_dir/('java.exe' if os.name=='nt' else 'java')
javac=bin_dir/('javac.exe' if os.name=='nt' else 'javac')
exports='java.base/jdk.internal.org.objectweb.asm=ALL-UNNAMED'
modified=['Heart2','OO0OO','OO0O','O00O00','O00OOOO','O00OO0O','OOO0O0']
host=b'127.0.0.1:15926'

def patch_config(cipher):
    key=len(cipher)&255
    plain=bytes(a^b for a,b in zip(cipher, bytes([key])+cipher[:-1]))
    plain,count=re.subn(rb'([sh])(?:\d+\.){3}\d+:5926',rb'\g<1>'+host,plain)
    if count!=5:
        raise ValueError(f'Expected five proxy endpoints, found {count}')
    plain,count=re.subn(rb'((?:http|socket)://)[^/\s]+',rb'\g<1>'+host,plain)
    if count!=3:
        raise ValueError(f'Expected three URI endpoints, found {count}')
    previous=len(plain)&255
    result=bytearray()
    for c in plain:
        previous^=c
        result.append(previous)
    return bytes(result)

out=work/'build'
out.mkdir(exist_ok=True)
with TemporaryDirectory(dir=out) as directory, ZipFile(original) as source:
    temp=Path(directory)
    classes=[]
    for name in modified:
        path=temp/(name+'.class')
        path.write_bytes(source.read(path.name))
        classes.append(str(path))
    subprocess.run([javac,'--add-exports',exports,'-d',temp,src/'Redirect.java'],check=True)
    subprocess.run([java,'--add-exports',exports,'-cp',temp,'Redirect',*classes],check=True)
    subprocess.run([javac,'--release','8','-cp',work/'工具/microemulator.jar','-d',temp,src/'LocalTransport.java'],check=True)
    artifact=temp/'kdjl_local.jar'
    with ZipFile(artifact,'w',ZIP_DEFLATED) as target:
        for info in source.infolist():
            data=source.read(info)
            if info.filename in {name+'.class' for name in modified}:
                data=(temp/info.filename).read_bytes()
            elif info.filename=='t/list.dat':
                data=patch_config(data)
            target.writestr(info,data)
        target.write(temp/'LocalTransport.class','LocalTransport.class')
    artifact.replace(out/artifact.name)
print(out/'kdjl_local.jar')
