from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import math
from html import escape

OUT=Path(__file__).resolve().parent
W,H,S=2400,1350,2
im=Image.new('RGB',(W*S,H*S),'#F6F8FC'); d=ImageDraw.Draw(im)
svg=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">', '<rect width="2400" height="1350" fill="#F6F8FC"/>']
INK='#172B4D'; MUTED='#536782'; LINE='#8A9BB2'
def font(size,bold=False):
    return ImageFont.truetype('C:/Windows/Fonts/malgunbd.ttf' if bold else 'C:/Windows/Fonts/malgun.ttf',int(size*S))
def text(x,y,value,size=28,color=INK,bold=False):
    d.text((x*S,y*S),value,font=font(size,bold),fill=color,anchor='lt')
    svg.append(f'<text x="{x}" y="{y}" dominant-baseline="text-before-edge" font-family="Malgun Gothic, sans-serif" font-size="{size}" font-weight="{700 if bold else 400}" fill="{color}">{escape(value)}</text>')
def rect(x,y,w,h,fill,stroke=None,r=22):
    d.rounded_rectangle((x*S,y*S,(x+w)*S,(y+h)*S),radius=r*S,fill=fill,outline=stroke,width=2*S)
    svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" stroke="{stroke or fill}" stroke-width="2"/>')
def path(points,color=LINE,width=4,dash=False,head=True):
    for (x1,y1),(x2,y2) in zip(points,points[1:]):
        if dash:
            length=math.hypot(x2-x1,y2-y1)
            for st in range(0,int(length),18):
                en=min(st+10,length)
                d.line(((x1+(x2-x1)*st/length)*S,(y1+(y2-y1)*st/length)*S,(x1+(x2-x1)*en/length)*S,(y1+(y2-y1)*en/length)*S),fill=color,width=width*S)
        else:
            d.line((x1*S,y1*S,x2*S,y2*S),fill=color,width=width*S)
    svg.append('<polyline points="'+' '.join(f'{x},{y}' for x,y in points)+f'" fill="none" stroke="{color}" stroke-width="{width}"'+(' stroke-dasharray="10 8"' if dash else '')+'/>')
    if head:
        (x0,y0),(x,y)=points[-2:]; a=math.atan2(y-y0,x-x0)
        pts=[(x,y),(x-15*math.cos(a)+8*math.sin(a),y-15*math.sin(a)-8*math.cos(a)),(x-15*math.cos(a)-8*math.sin(a),y-15*math.sin(a)+8*math.cos(a))]
        d.polygon([(px*S,py*S) for px,py in pts],fill=color)
        svg.append('<polygon points="'+' '.join(f'{px},{py}' for px,py in pts)+f'" fill="{color}"/>')
def card(x,y,w,h,kicker,title,lines,color):
    rect(x,y,w,h,'#FFFFFF','#DCE4EF')
    rect(x+24,y+25,w-48,45,color,r=10)
    text(x+39,y+32,kicker,22,'#FFFFFF',True)
    text(x+28,y+95,title,34,INK,True)
    for i,line in enumerate(lines):
        assert d.textlength(line,font=font(25)) <= (w-54)*S, line
        text(x+28,y+160+i*40,line,25,MUTED)

text(100,77,'습득물 공고 등록 구조',64,INK,True)
text(103,169,'원본 사진으로 분류·특징 추출 → 공개 단계에서 마스킹 → 담당자 승인 후 게시',31,MUTED)
text(104,263,'분류·설명문 처리',25,INK,True)
card(100,330,280,290,'INPUT','원본 사진',['업로드 이미지','Sol·Luna에 입력'], '#6A7C95')
card(450,330,390,290,'01  /  SOL · 1회','대·소 동시분류',['카테고리 + 조건','대분류·소분류 확정','reasoning: low'], '#2764DC')
card(910,330,390,290,'02  /  LUNA · 1회','특징 추출',['원본 사진 + 확정 분류','물품명·색상·특징','분류 결과는 유지'], '#087F82')
card(1370,330,390,290,'03  /  CODE','개인정보 마스킹',['게시용 사진 가리기','공개·본인확인용 구분','비공개 정보 제외'], '#7555B6')
card(1830,330,430,290,'04  /  LUNA · 1회','공개 설명문 작성',['공개 정보만 입력','공고용 문장 작성','분류 결과는 유지'], '#087F82')
for x1,x2 in [(380,450),(840,910),(1300,1370),(1760,1830)]:path([(x1+8,475),(x2-10,475)])
path([(2045,620),(2045,840)])
text(2070,715,'초안 확인',25,MUTED)
path([(1830,895),(1800,895),(1800,741),(1105,741),(1105,631)],'#BA7B2A',3,True)
text(1114,684,'수정 요청: 특징·설명 재작성, 분류 유지',26,'#966021',True)
text(104,794,'승인·게시 처리',25,INK,True)
card(1830,850,430,280,'05  /  HUMAN + CODE','담당자 승인',['마스킹 사진·초안 확인','approval 노드가 대기','폐기 선택 시 종료'], '#B87126')
card(1370,850,390,280,'06  /  MCP TOOL','publish_notice',['호출 주체: approval','담당자 승인 후 호출','LLM의 자율 게시 없음'], '#2C4A70')
path([(1820,990),(1770,990)])
text(1775,944,'승인',20,'#966021',True)
path([(1360,990),(1310,990)])
rect(450,850,850,280,'#FFFFFF','#DCE4EF')
rect(474,875,802,45,'#2C4A70',r=10)
text(489,882,'07  /  DATABASE',22,'#FFFFFF',True)
text(478,945,'공개 공고',32,INK,True)
text(478,1000,'분류·설명문·마스킹 사진',25,MUTED)
text(478,1043,'공개 페이지에 게시',25,MUTED)
path([(867,947),(867,1091)],'#DCE4EF',2,False,False)
text(902,945,'본인확인용 정보',32,INK,True)
text(902,1000,'특징·확인 질문·답',25,MUTED)
text(902,1043,'공개 공고와 분리 저장',25,MUTED)
rect(100,1195,2160,88,'#E8EEF8',r=18)
text(130,1222,'정상 AI 호출: Sol 1회 + Luna 2회     |     분류 검토기 없음     |     게시 도구 권한: approval만',29,INK,True)
text(100,1311,'현재 구현 기준 · 2026.12.04',18,MUTED)
svg.append('</svg>')
(OUT/'notice_pipeline_20261204.svg').write_text('\n'.join(svg),encoding='utf-8')
im.resize((W,H),Image.Resampling.LANCZOS).save(OUT/'notice_pipeline_20261204.png')
print(OUT/'notice_pipeline_20261204.png')
