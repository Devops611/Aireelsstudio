from director import plan, STYLES
import re

def batch(x, *, generate=None, model_source=None):
    count=int(x.get('count',1))
    if not 1<=count<=8: raise ValueError('Batch size must be 1-8')
    result=[]
    for i in range(count):
        p=plan(x, generate=generate); topic=p['topic']; scenes=p['scenes']; style=x.get('style','auto')
        if style=='auto': style=STYLES[i%len(STYLES)]
        if style not in STYLES: raise ValueError('Invalid style')
        # A variant may change the palette, never the Director's subject or
        # geometry choice. Cycling arbitrary 3D shapes broke narration meaning.
        title=f'{topic} - {i+1}'
        result.append(dict(title=title,script='\n'.join(s['narration'] for s in scenes),storyboard=scenes,target_seconds=p['target_seconds'],pacing_mode=p['pacing_mode'],speed=p['speed'],style=style,language=p['language'],reference_style=x.get('reference_style'),voice_provider=x.get('voice_provider','offline'),publishing={'title':title,'description':' '.join(s['narration'] for s in scenes),'hashtags':['#'+w for w in re.findall(r'\w+',topic)[:5]]+['#Reels']},variant=i+1))
        if model_source is not None:
            result[-1]['model_source']=dict(model_source)
    return result
