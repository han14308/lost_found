"""Post-hoc error diagnostics. Never relabel ground truth or call a model."""
from collections import Counter
import html
import json
from pathlib import Path
from PIL import Image,ImageOps

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'output/fresh245_difficulty_review_20261202'
DATA=ROOT/'output/training_api_fresh_max5_20261202'
KEYS=['sol_baseline','sol_proposed','luna_baseline','luna_proposed']
LABELS=dict(zip(KEYS,['Sol 기본','Sol 제안','Luna 기본','Luna 제안']))
NOTES={
 'T02_02.jpg':('난도·크기 단서 부족','금속 고리만 보이고 크기 비교 대상이 없어 반지·팔찌 구분이 어려울 수 있습니다.'),
 'T05_03.jpg':('난도·펼쳐진 형태','캐릭터가 그려진 띠 형태로 보여 착용 상태를 알기 어렵습니다. 이름은 팔찌입니다.'),
 'T05_05.png':('라벨 기준 점검','십자가가 달린 긴 구슬 줄이 보입니다. 팔찌·목걸이·종교용 소품 경계를 검토해야 합니다.'),
 'T12_05.png':('정보 부족','책 뒷표지 중심 사진입니다. 사진만으로 만화책인지 확정하기 어렵습니다.'),
 'T13_03.jpg':('라벨 기준 점검','책 제목이 보입니다. 기타서적·소설 구분은 제목과 원본 라벨을 재검토해야 합니다. 제목 지식만으로 확정하지 않았습니다.'),
 'T16_05.jpg':('사진·이름 점검','흰색 봉투와 함께 전선이 든 포장이 보입니다. 서류 내용물은 확인되지 않습니다.'),
 'T21_03.jpg':('내용물 비가시','닫힌 악기용 가방만 보입니다. 이름의 관악기를 사진에서 직접 확인할 수 없습니다.'),
 'T23_03.jpg':('내용물 비가시','닫힌 기타용 가방만 보입니다. 내부 악기는 보이지 않습니다.'),
 'T23_04.jpg':('내용물 비가시','닫힌 케이스 두 개가 보입니다. 내부 바이올린은 직접 보이지 않습니다.'),
 'T24_02.jpg':('라벨 점검 우선','팬플루트가 명확히 보입니다. 후보 기타악기보다 관악기 분류를 우선 검토할 사례입니다.'),
 'T24_03.jpg':('라벨 점검 우선','케이스 안에 분해된 클라리넷 형태의 관악기가 보입니다. 후보 기타악기 라벨을 점검해야 합니다.'),
 'T26_02.jpg':('사진·이름 점검 우선','사진에 지폐 형태가 보입니다. 원본 이름 온누리상품권과 사진의 대응을 먼저 확인해야 합니다.'),
 'T28_02.jpg':('난도·글자 판독','인쇄된 종이 뒷면 중심 사진입니다. 복권인지 일반 서류인지 확인하려면 세부 글자 검토가 필요합니다.'),
 'T30_02.jpg':('라벨·실물 점검','포장 속 니트 물품이라 착용 형태가 불분명합니다. 모자 라벨을 원본 해상도로 확인해야 합니다.'),
 'T37_01.jpg':('난도·형태 유사','직사각형 금속판처럼 보이는 소품입니다. 이름은 차량용 방향제이며 번호판과 형태가 비슷해 보입니다.'),
 'T46_01.jpg':('사진·이름 점검 우선','케이블이 감긴 전자기기 형태가 보이며 사원증은 보이지 않습니다. 이름과 사진의 대응을 확인해야 합니다.'),
}

def read(p):return json.loads(p.read_text(encoding='utf-8'))
def write(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def pair(d):return d['category'],d['sub_category']

def group_stats(runs,names,meta):
    result=Counter()
    for n in names:
        gold=pair(meta[n]);pred=[pair(runs[k][n]['pred']) for k in KEYS]
        correct=[p==gold for p in pred]
        result['all_four_wrong']+=not any(correct)
        result['all_four_correct']+=all(correct)
        result['all_four_major_wrong']+=all(p[0]!=gold[0] for p in pred)
        result['unanimous_alternative']+=len(set(pred))==1 and pred[0]!=gold
    return {'items':len(names),**result}

def main():
    OUT.mkdir(exist_ok=True);(OUT/'previews').mkdir(exist_ok=True)
    metadata={r['image_name']:r for r in read(DATA/'dataset.json')}
    runs={}
    for key in KEYS:
        model,arm=key.split('_')
        runs[key]={r['image_name']:r for r in read(ROOT/f'output/fresh245_gpt6{model}_20261202/{arm}_results.json')}
    common=set.intersection(*[{n for n,r in rs.items() if not r['error_type']} for rs in runs.values()])
    groups={k:[] for k in ['common','any_wrong','all_four_wrong','all_four_major_wrong','unanimous_alternative','both_baselines_wrong','sol_improved','sol_regressed','luna_improved','luna_regressed']}
    cases=[]
    for n in sorted(common):
        m=metadata[n];gold=pair(m);pred={k:pair(runs[k][n]['pred']) for k in KEYS};correct={k:p==gold for k,p in pred.items()}
        tags=['common']
        if not all(correct.values()):tags.append('any_wrong')
        if not any(correct.values()):tags.append('all_four_wrong')
        if all(p[0]!=gold[0] for p in pred.values()):tags.append('all_four_major_wrong')
        if len(set(pred.values()))==1 and not any(correct.values()):tags.append('unanimous_alternative')
        if not correct['sol_baseline'] and not correct['luna_baseline']:tags.append('both_baselines_wrong')
        for model in ['sol','luna']:
            a,b=correct[model+'_baseline'],correct[model+'_proposed']
            if not a and b:tags.append(model+'_improved')
            if a and not b:tags.append(model+'_regressed')
        for tag in tags:groups[tag].append(n)
        note=NOTES.get(n)
        case={'image_name':n,'image_sha256':m['image_sha256'],'candidate_label':gold,'original_name':m['item_name'],
            'source_label':[m['source_category'],m['source_sub_category']],
            'predictions':pred,'correct_against_candidate':correct,'groups':tags,
            'visual_review':{'status':note[0],'observation':note[1],'label_changed':False} if note else None}
        cases.append(case)
        if 'any_wrong' in tags:
            preview=OUT/'previews'/(Path(n).stem+'.jpg')
            with Image.open(DATA/'images'/n) as img:
                im=ImageOps.exif_transpose(img).convert('RGB');im.thumbnail((1000,850));im.save(preview,quality=82)
    class_rows=[]
    for label in sorted({pair(metadata[n]) for n in common}):
        names=[n for n in common if pair(metadata[n])==label]
        wrong=[n for n in names if n in groups['all_four_wrong']]
        class_rows.append({'category':label[0],'sub_category':label[1],'items':len(names),'all_four_wrong':len(wrong),'rate':len(wrong)/len(names)})
    class_rows.sort(key=lambda r:(-r['all_four_wrong'],-r['rate'],r['category']))
    transitions={model:{'improved':len(groups[model+'_improved']),'regressed':len(groups[model+'_regressed'])} for model in ['sol','luna']}
    hard=groups['both_baselines_wrong']
    recovery={k:sum(pair(runs[k][n]['pred'])==pair(metadata[n]) for n in hard) for k in ['sol_proposed','luna_proposed']}
    old_paths={'sol_baseline':'gpt6sol_comparison191_20261202/baseline_results.json','sol_proposed':'gpt6sol_comparison191_20261202/proposed_results.json',
        'luna_baseline':'joint_categories191_evaluation_20261202/results.json','luna_proposed':'noverify191_evaluation_20261202/results.json'}
    old={k:{r['image_name']:r for r in read(ROOT/'output'/path)} for k,path in old_paths.items()}
    old_names=set.intersection(*[{n for n,r in rs.items() if not r['error_type']} for rs in old.values()])
    old_meta={n:r['gold'] for n,r in old['sol_baseline'].items()}
    controlled=[]
    for model in ['sol','luna']:
        key=model+'_baseline';shared=set(pair(r['gold']) for r in old[key].values())&set(pair(m) for m in metadata.values())
        def balanced(rs):
            return sum(sum(pair(r['pred'])==label for r in rs if pair(r['gold'])==label)/sum(pair(r['gold'])==label for r in rs) for label in shared)/len(shared)
        controlled.append({'model':model,'shared_subclasses':len(shared),'old_class_balanced_accuracy':balanced(list(old[key].values())),
            'new_class_balanced_accuracy':balanced(list(runs[key].values()))})
    summary={'comparison_common_items':len(common),'groups':{k:len(v) for k,v in groups.items()},'transitions':transitions,
        'baseline_joint_error_subset':{'items':len(hard),'proposed_correct':recovery},
        'old191':group_stats(old,old_names,old_meta),'new_common':group_stats(runs,common,metadata),
        'class_distribution_control_baselines':controlled,'class_errors':class_rows,'visual_reviewed':len(NOTES),
        'limitations':['API failures excluded; all four results exist for these 169 images.',
            'Error subsets selected after observing predictions; not an independent difficulty benchmark.',
            'Agreement among models does not establish the correct label.',
            'Only 16 consensus alternatives were visually reviewed; observations are not final labels.',
            'Old labels were reviewed; new labels are name/API-selected candidates. Difficulty and label quality are confounded.',
            'No API calls or label edits were made.']}
    write(OUT/'analysis.json',summary);write(OUT/'cases.json',cases);write(OUT/'groups.json',groups)
    write(OUT/'hard_cases_45.json',[c for c in cases if 'all_four_wrong' in c['groups']])
    write(OUT/'label_review_16.json',[c for c in cases if 'unanimous_alternative' in c['groups']])
    e=html.escape
    options=[('unanimous_alternative','같은 다른 분류 선택'),('all_four_wrong','네 조합 모두 오답 처리'),('any_wrong','한 조합 이상 오답 처리'),('both_baselines_wrong','두 기본 방식 공통 오답'),('sol_improved','Sol 제안에서 개선'),('sol_regressed','Sol 제안에서 악화'),('luna_improved','Luna 제안에서 개선'),('luna_regressed','Luna 제안에서 악화')]
    page=['<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>245장 공통 오답·라벨 검토</title><style>body{font:16px/1.5 system-ui;margin:24px;background:#f5f6fa;color:#172236}header{position:sticky;top:0;background:white;padding:14px;z-index:1;border-bottom:1px solid #ddd}.cases{display:grid;grid-template-columns:repeat(auto-fit,minmax(400px,1fr));gap:16px}article{background:white;padding:16px;border:1px solid #ddd;border-radius:10px}img{width:100%;height:300px;object-fit:contain}table{border-collapse:collapse;width:100%}td,th{padding:7px;border:1px solid #ddd}.ok{color:#167438}.bad{color:#a23333}.note{background:#fff4d5;padding:12px}select,input{font:inherit;padding:8px;max-width:95%}[hidden]{display:none!important}</style>',
        '<header><b>사진별 공통 오답·라벨 점검</b><p>API 실패를 뺀 공통 169장. 이름 기반 후보 라벨은 미확정입니다. 모델 일치만으로 정답을 바꾸지 않았습니다.</p><select id="filter">']
    page += [f'<option value="{key}">{title} · {len(groups[key])}장</option>' for key,title in options]
    page+=['</select> <input id="search" placeholder="물품명·분류·파일명 검색"><span id="count"></span></header><p>사진을 누르면 원본이 열립니다. 아래 관찰 메모는 표적 검토한 16장에만 있으며, 라벨 수정 제안은 확정 정답이 아닙니다.</p><div class="cases">']
    for c in cases:
        if 'any_wrong' not in c['groups']:continue
        n=c['image_name'];text=' '.join([n,c['original_name'],*c['candidate_label']])
        page.append(f'<article data-tags="{e(" ".join(c["groups"]))}" data-search="{e(text.lower())}"><h3>{e(n)} · {e(c["original_name"])}</h3><a href="../training_api_fresh_max5_20261202/images/{e(n)}"><img loading="lazy" src="previews/{e(Path(n).stem)}.jpg"></a><p><b>후보 라벨:</b> {e(" > ".join(c["candidate_label"]))}<br><small>API 원본 분류: {e(" > ".join(c["source_label"]))}</small></p>')
        if c['visual_review']:page.append(f'<p class="note"><b>{e(c["visual_review"]["status"])}</b><br>{e(c["visual_review"]["observation"])}</p>')
        page.append('<table><tr><th>모델·방식</th><th>예측</th><th>후보와 일치</th></tr>')
        for key in KEYS:
            correct=c['correct_against_candidate'][key]
            page.append(f'<tr><td>{LABELS[key]}</td><td>{e(" > ".join(c["predictions"][key]))}</td><td class="{"ok" if correct else "bad"}">{"일치" if correct else "불일치"}</td></tr>')
        page.append('</table></article>')
    page+=['</div><script>const filter=document.getElementById("filter"),search=document.getElementById("search"),cards=[...document.querySelectorAll("article")];function refresh(){let n=0;for(const c of cards){const show=c.dataset.tags.split(" ").includes(filter.value)&&c.dataset.search.includes(search.value.toLowerCase());c.hidden=!show;if(show)n++;}document.getElementById("count").textContent=" 표시 "+n+"장";}filter.addEventListener("change",refresh);search.addEventListener("input",refresh);refresh();</script></html>']
    (OUT/'review.html').write_text('\n'.join(page),encoding='utf-8')
    md=['# 신규 사진 공통 오답·라벨 점검','',
        '이번 점수 하락을 사진 난도만의 문제로 확정할 수 없습니다. 이름 기반 후보 라벨과 사진의 대상이 다른 사례, 내용물이 보이지 않는 사례, 구분이 어려운 사례가 함께 있습니다.','',
        f'- 네 조합 공통 성공: {len(common)}장',f'- 네 조합 모두 대·소분류 불일치: {len(groups["all_four_wrong"])}장',
        f'- 네 조합이 동일한 다른 분류 선택: {len(groups["unanimous_alternative"])}장',f'- 네 조합 모두 대분류 불일치: {len(groups["all_four_major_wrong"])}장','',
        '| 공통 169장 | 기본 오답 → 제안 정답 | 기본 정답 → 제안 오답 | 순증 |','|---|---:|---:|---:|']
    md += [f'| {model.title()} | {v["improved"]} | {v["regressed"]} | +{v["improved"]-v["regressed"]} |' for model,v in transitions.items()]
    md+=['','공통 오답으로 선별한 사진은 오답 여부로 뽑은 집합입니다. 이 집합의 점수로 모델의 전체 성능이나 객관적인 난도를 판단하면 안 됩니다.','',
        '| 직접 본 사례 | 관찰 |','|---|---|']
    md += [f'| {n} | {observation} |' for n,(status,observation) in NOTES.items()]
    md+=['','기존 191장은 검수된 라벨이고 신규 세트는 미검수 후보 라벨입니다. 사진 검수 없이 두 세트 점수 차이를 순수 난도 차이라고 해석할 수 없습니다. 모델 합의만으로 라벨을 수정하거나 사례를 삭제하지 않았습니다.','',
        'review.html에서 사진·후보 라벨·네 조합 예측을 함께 비교할 수 있습니다. hard_cases_45.json과 label_review_16.json에 별도 목록을 저장했습니다. API 재호출은 없었습니다.']
    (OUT/'ANALYSIS.md').write_text('\n'.join(md)+'\n',encoding='utf-8')
    assert len(groups['common'])==169 and len(groups['all_four_wrong'])==45 and len(groups['unanimous_alternative'])==16
    print(json.dumps({k:v for k,v in summary.items() if k not in ['class_errors','limitations']},ensure_ascii=False))

if __name__=='__main__':main()
