"""Lightweight production pause budgeting, using reviewed acoustic boundaries."""
import copy

def reviewed_slice(duration,quality):
 acoustic=quality.get('acoustic',{});words=quality.get('wordTimes') or []
 first=acoustic.get('energyLeadingSeconds');tail=acoustic.get('energyTrailingSeconds')
 if first is None:first=0
 last=duration-tail if tail is not None else duration
 if words:first=min(first,words[0]['start']);last=max(last,words[-1]['end'])
 start=max(0,first-.075);end=min(duration,last+.14)
 if start<.16:start=0
 if duration-end<.2:end=duration
 if end-start<.35:start,end=0,duration
 return {'start':round(start,6),'end':round(end,6),'speechStart':first,'speechEnd':last,'keptLeading':first-start,'keptTrailing':end-last,'removedPadding':start+duration-end}

def rebase_words(quality,edge):
 q=copy.deepcopy(quality);duration=edge['end']-edge['start']
 if q.get('wordTimes'):q['wordTimes']=[{**w,'start':max(0,min(duration,w['start']-edge['start'])),'end':max(0,min(duration,w['end']-edge['start']))} for w in q['wordTimes']]
 return q
