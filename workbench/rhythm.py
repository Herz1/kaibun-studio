"""Meaningful pauses and emphasis, independent of subtitle page length."""
import re

def pause_after(text,style='calm'):
    text=text.rstrip('」』”’ ')
    if re.search('[…—―]',text[-4:]):return .65 if style in ('crying','sad','worried') else .48
    if text.endswith(('？','?')):return .45
    if text.endswith(('！','!')):return .35 if style=='angry' else .42
    if text.endswith(('。','；',';')):return .34
    if text.endswith(('、','，',',')):return .17 if style not in ('crying','sad') else .24
    return .25

def speech_rate(line,text):
    if line.get('speechRate') is not None:return max(.7,min(1.3,float(line['speechRate'])))
    style=line.get('voiceStyle','calm')
    rate={'crying':.9,'sad':.94,'worried':.95,'relaxed':.95,'embarrassed':.97,'angry':.97,'surprised':.98,'happy':1.01}.get(style,1.0)
    if re.search('行かないで|置いていか|大切|本当に|お願い|大好き',text):rate-=.03
    return max(.85,rate)

def apply_rhythm(project):
    for si,scene in enumerate(project['scenes']):
        if not scene.get('backgroundPauseManual'):
            scene['backgroundPause']=0 if si==0 and all(l.get('lockedAudio') for l in scene['lines']) else 1.0
        scene['actorFade']=.22 if scene['backgroundPause'] else 0
        previous=None
        for line in scene['lines']:
            if not line.get('preGapManual'):
                line['preGap']=1.0 if previous and line['speaker']!=previous and line.get('text') else 0
            if line.get('text'):
                line['postGap']=max(.3,pause_after(line['text'],line.get('voiceStyle','calm')))
                if line.get('audioDuration'):line['duration']=line['audioDuration']+line['postGap']
                previous=line['speaker']
            elif line.get('hideDialogue'):line['hideCast']=True
    return project
