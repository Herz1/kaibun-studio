"""仅用临时副本核验旧工程全部字段与编译时间。"""
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from core import ROOT
from kbs.sb import model, importers, compile


def differences(a,b,path=''):
    if type(a) != type(b):
        if isinstance(a,(int,float)) and isinstance(b,(int,float)) and a==b:
            return []
        return [path]
    if isinstance(a,dict):
        return [path+'/'+k for k in a.keys()^b.keys()] + [p for k in a.keys()&b.keys() for p in differences(a[k],b[k],path+'/'+k)]
    if isinstance(a,list):
        return [path+'/length'] if len(a)!=len(b) else [p for i,(x,y) in enumerate(zip(a,b)) for p in differences(x,y,path+'/'+str(i))]
    return [] if a==b else [path]


class Legacy(unittest.TestCase):
    def test_w2_fields_roundtrip(self):
        line=dict(id='beat1',speaker='mano',text='はい。',translation='好。',duration=2,
                  activeCast=[{'character':'mano','hidden':False}],phoneMode='incoming-call')
        project=dict(id='w2-native',title='来电',scenes=[dict(id='s01',name='午后',lines=[line])])
        board,measured=importers.convert(project)
        self.assertEqual(board['scenes'][0]['beats'][0]['legacy']['activeCast'],line['activeCast'])
        self.assertEqual(differences(compile.build(board,measured)[0],project),[])

