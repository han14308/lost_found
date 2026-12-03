"""Combine completed fresh-245 results without mixing them with the older test set."""
import hashlib
import html
import json
from pathlib import Path
from common import metric

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'output/fresh245_comparison_20261202'

def read(p):return json.loads(p.read_text(encoding='utf-8'))
def write(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')

def main():
    OUT.mkdir(exist_ok=True)
    data={}
    successful_rows={}
    gold_hashes=set()
    for model in ['sol','luna']:
        folder=ROOT/f'output/fresh245_gpt6{model}_20261202'
        summary=read(folder/'comparison.json')
        assert summary['complete'] and summary['expected']==245
        assert summary['model']==f'gpt-6-{model}'
        gold=read(folder/'annotations.json')
        gold_hashes.add(hashlib.sha256((folder/'annotations.json').read_bytes()).hexdigest())
        for arm in ['baseline','proposed']:
            metrics=summary[arm]
            assert metrics['completed']==245
            rows=read(folder/(arm+'_results.json'))
            calls=[call for r in rows for call in r['usage']['details']]
            metrics['tokens']['cache_creation_input_tokens']=sum((c.get('usage_metadata') or {}).get('input_token_details',{}).get('cache_creation',0) for c in calls)
            assert len(calls)==metrics['tokens']['calls']
            saved_calls=[read(p) for p in (folder/'usage_calls'/arm).rglob('*.json')]
            assert {c['run_id'] for c in saved_calls}=={c['run_id'] for c in calls},'Unaccounted API call: include its usage before reporting totals'
            assert len(saved_calls)==len(calls),'Repeated call IDs'
            assert sum(c['usage']['total_tokens'] for c in calls if c['usage'])==metrics['tokens']['total_tokens']
            assert all(r['gold']=={'category':g['category'],'sub_category':g['sub_category']} for r,g in zip(rows,gold))
            successful=[r for r in rows if not r['error_type']]
            key=f'{model}_{arm}'
            successful_rows[key]=successful
            metrics['evaluated']=len(successful)
            metrics['excluded_errors']=len(rows)-len(successful)
            metrics['mean_seconds_all_attempts']=metrics['mean_seconds']
            metrics['mean_seconds']=sum(r['seconds'] for r in successful)/len(successful) if successful else None
            for level,fn in [('major',lambda d:d['category']),('joint',lambda d:(d['category'],d['sub_category']))]:
                metrics[level]=metric([fn(r['gold']) for r in successful],[fn(r['pred']) for r in successful])
            data[key]=metrics
            rows=successful
            majors=sorted({r['gold']['category'] for r in rows})
            predictions=sorted(set(majors)|{r['pred']['category'] or '(error)' for r in rows})
            matrix=[[sum(r['gold']['category']==a and (r['pred']['category'] or '(error)')==b for r in rows) for b in predictions] for a in majors]
            assert sum(map(sum,matrix))==len(rows)
            write(OUT/f'{model}_{arm}_major_confusion.json',{'policy':'execution failures excluded','items':len(rows),'true_labels':majors,'predicted_labels':predictions,'matrix':matrix})
    assert len(gold_hashes)==1
    result={'items':245,'candidate_labels':True,'major_classes':20,'supported_subclasses':55,'allowed_subclasses':62,'results':data,
        'metric_policy':'Exclude execution failures entirely from ACC and Macro-F1. Average Macro-F1 over gold-supported classes in each evaluated subset. Token totals retain all attempts.',
        'limitations':['Labels are API/name-selected candidates, not human-reviewed ground truth.',
            'Successful subsets differ across methods. Their Macro-F1 supports also differ; use common_successful for a same-photo comparison.',
            'Models receive photos and frozen prompts, not original API names/colors/descriptions or candidate labels.',
            'Cached tokens are included in input; reasoning tokens are included in output. Do not add them again.',
            'Usage is API-reported, not estimated. Failed hidden SDK attempts without usage cannot be quantified.',
            'Both methods are rerun with gpt-6-sol and gpt-6-luna, temperature=0 and reasoning_effort=none.']}
    result['combined_tokens']={key:sum(v['tokens'][key] for v in data.values()) for key in ['input_tokens','output_tokens','total_tokens','cached_input_tokens','cache_creation_input_tokens','calls','reported_calls']}
    result['combined_tokens']['complete']=all(v['tokens']['complete'] for v in data.values())
    result['per_model_tokens']={model:{key:sum(data[f'{model}_{arm}']['tokens'][key] for arm in ['baseline','proposed']) for key in ['input_tokens','output_tokens','total_tokens','cached_input_tokens']} for model in ['sol','luna']}
    result['all_inferences_successful']=all(v['errors']==0 for v in data.values())
    result['execution_status']='finished' if result['all_inferences_successful'] else 'blocked_credit_balance_exhausted'
    result['remaining_failed_images']={key:v['errors'] for key,v in data.items() if v['errors']}
    if not result['all_inferences_successful']:
        result['limitations'].append('Luna retry returned HTTP 429 credit_balance_exhausted. Failed rows are excluded from metrics. Usage totals still retain every reported call, including retries.')
    common_names=set.intersection(*[{r['image_name'] for r in rows} for rows in successful_rows.values()])
    common_results={}
    for key,rows in successful_rows.items():
        selected=[r for r in rows if r['image_name'] in common_names]
        common_results[key]={'evaluated':len(selected)}
        for level,fn in [('major',lambda d:d['category']),('joint',lambda d:(d['category'],d['sub_category']))]:
            common_results[key][level]=metric([fn(r['gold']) for r in selected],[fn(r['pred']) for r in selected])
    result['common_successful']={'items':len(common_names),'image_names':sorted(common_names),'results':common_results}
    status_text=(f"API 크레딧 소진으로 실패한 제안 방식 Sol {data['sol_proposed']['errors']}건, Luna {data['luna_proposed']['errors']}건을 성능 계산에서 제외했습니다. API 재호출 없이 기존 성공 결과를 재집계했습니다." if not result['all_inferences_successful'] else '모든 조합의 245장 추론을 성공적으로 완료했습니다.')
    write(OUT/'comparison.json',result)
    lines=['신규 API 사진 245장 · Sol/Luna 기본·제안 방식 비교','',
        status_text,
        '검수 전 후보 라벨 기준 예비 평가입니다. 확정 정답 기반 최종 성능이 아닙니다.',
        '동일 사진·후보 라벨·프롬프트, temperature=0, reasoning_effort=none.',
        '기본: 카테고리 목록만 제공해 대·소분류를 함께 결정.',
        '제안: 사진 판독 → 상세 대분류 → 소분류, 필요 시 1회 분류 수정.',
        'ACC 분모와 MF1 계산에서 실행 실패를 제외합니다. MF1은 각 성공 부분집합의 정답이 있는 클래스만 평균합니다.',
        '입력 토큰에 캐시 토큰 포함, 출력 토큰에 추론 토큰 포함. 중복 가산 금지.','']
    table=[]
    for key,m in data.items():
        model,arm=key.split('_');t=m['tokens'];label=f'{model.title()} / '+('기본' if arm=='baseline' else '제안')
        values=[label,f"{m['major']['accuracy']:.2%}",f"{m['major']['macro_f1']:.4f}",f"{m['joint']['accuracy']:.2%}",f"{m['joint']['macro_f1']:.4f}",f"{t['input_tokens']:,}",f"{t['output_tokens']:,}",f"{t['total_tokens']:,}",f"{t['cached_input_tokens']:,}",f"{t['mean_total_per_image']:,.1f}"]
        table.append(values)
        lines += [label,f"  평가 {m['evaluated']}장 / 실패 제외 {m['excluded_errors']}장 / 대분류 {m['major']['supported_classes']}개·소분류 {m['joint']['supported_classes']}개",f"  대분류 ACC {values[1]} / MF1 {values[2]}",f"  대·소분류 ACC {values[3]} / MF1 {values[4]}",
            f"  입력 {values[5]} / 출력 {values[6]} / 합계 {values[7]} 토큰",f"  입력 중 캐시 {values[8]} / 출력 중 추론 {t['reasoning_tokens']:,}",
            f"  입력 중 캐시 생성 {t['cache_creation_input_tokens']:,} 토큰 (usage_metadata에 반환된 값)",
            f"  전체 시도 245장당 평균 {values[9]} 토큰 / 성공 건 평균 처리 {m['mean_seconds']:.2f}초",f"  호출 {t['calls']} / usage 확인 {t['reported_calls']} / 실행 오류 {m['errors']}",'']
    common_table=[]
    lines+=['',f'네 조합 모두 성공한 공통 {len(common_names)}장 기준']
    for key,m in common_results.items():
        model,arm=key.split('_');label=f'{model.title()} / '+('기본' if arm=='baseline' else '제안')
        values=[label,f"{m['major']['accuracy']:.2%}",f"{m['major']['macro_f1']:.4f}",f"{m['joint']['accuracy']:.2%}",f"{m['joint']['macro_f1']:.4f}"]
        common_table.append(values);lines.append(' / '.join(values))
    lines+=['API 원본 이름·색상·설명과 후보 정답은 모델 입력에 포함하지 않았습니다.',
        '토큰은 사진 판독 및 분류의 모든 응답 usage를 합산했습니다. 응답 없는 실패 재시도의 사용량은 알 수 없습니다.']
    lines+=['',f"전체 4개 조합 합계: {result['combined_tokens']['total_tokens']:,} 토큰"]
    lines += [f"{model.title()} 두 방식 합계: {totals['total_tokens']:,} 토큰" for model,totals in result['per_model_tokens'].items()]
    (OUT/'RESULTS.txt').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    md=['# 신규 245장 Sol·Luna 성능 및 토큰 비교','',
        '**실행 상태:** '+status_text,'',
        '**검수 전 후보 라벨 기준 예비 평가입니다.** 물품명/API 분류로 선정한 라벨과의 일치율이며, 확정 정답 기반 최종 성능이 아닙니다.','',
        '| 모델·방식 | 성공 평가 수 | 대분류 ACC | 대분류 MF1 | 대·소분류 ACC | 대·소분류 MF1 | 제외 수 |',
        '|---|---:|---:|---:|---:|---:|---:|']
    md+=['| '+' | '.join([row[0],str(metrics['evaluated'])]+row[1:5]+[str(metrics['errors'])])+' |' for row,metrics in zip(table,data.values())]
    md+=['',f'**동일 사진 비교: 네 조합 모두 성공한 공통 {len(common_names)}장**','',
        '| 모델·방식 | 대분류 ACC | 대분류 MF1 | 대·소분류 ACC | 대·소분류 MF1 |','|---|---:|---:|---:|---:|']
    md+=['| '+' | '.join(row)+' |' for row in common_table]
    md+=['','토큰량은 실패·재시도를 포함한 모든 호출의 확인된 사용량을 유지했습니다. 아래 평균의 분모는 성공 수가 아니라 전체 시도 사진 245장입니다.','',
        '| 모델·방식 | 입력 토큰 | 출력 토큰 | 총 토큰 | 입력 중 캐시 | 시도 사진당 평균 |',
        '|---|---:|---:|---:|---:|---:|']
    md+=['| '+' | '.join([row[0]]+row[5:])+' |' for row in table]
    md+=['',f"**응답에서 확인된 전체 사용량: {result['combined_tokens']['total_tokens']:,} 토큰.**",
        f"API 호출 {result['combined_tokens']['calls']:,}건 중 usage 기록 {result['combined_tokens']['reported_calls']:,}건.",'',
        '캐시 토큰은 입력 토큰에 포함됩니다. 사진 판독·단계별 분류·분류 수정 호출까지 실제 API usage를 합산했습니다. 응답 없이 실패한 SDK 내부 재시도 토큰은 측정할 수 없습니다.','',
        '기본 방식은 카테고리 목록만으로 대·소분류를 함께 결정합니다. 제안 방식은 사진 판독 후 상세 대분류와 소분류를 결정하며 필요한 경우 1회 수정합니다. 두 모델 모두 temperature=0, reasoning_effort=none입니다. 원본 API 이름·색상·설명과 후보 라벨은 모델 입력에 넣지 않았습니다.','',
        '실행 실패는 ACC 분모와 MF1에서 모두 제외합니다. MF1은 해당 성공 부분집합의 정답 클래스만 평균합니다. 기본 방식은 대분류 20개·소분류 55개, Sol 제안은 19개·50개, Luna 제안은 20개·52개입니다. 개별 성공 표는 사진 집합이 다르므로 방식 간 직접 비교에는 공통 성공 표를 사용하세요.','']
    (OUT/'RESULTS.md').write_text('\n'.join(md),encoding='utf-8')
    headings=['모델/방식','대분류 ACC','대분류 MF1','대·소 ACC','대·소 MF1','입력','출력','합계','입력 중 캐시','장당 평균']
    page='<html lang="ko"><meta charset="utf-8"><title>245장 성능·토큰 비교</title><style>body{font:16px/1.6 system-ui;margin:32px}table{border-collapse:collapse}td,th{border:1px solid #ddd;padding:9px}pre{white-space:pre-wrap}</style><h1>245장 성능·토큰 비교</h1><p>검수 전 후보 라벨 기준 예비 평가</p><table><tr>'
    page+=''.join('<th>'+html.escape(x)+'</th>' for x in headings)+'</tr>'
    page+=''.join('<tr>'+''.join('<td>'+html.escape(x)+'</td>' for x in row)+'</tr>' for row in table)
    page+='</table><p>성공 수: '+html.escape(', '.join(f"{k}: {v['evaluated']}장" for k,v in data.items()))+'</p><pre>'+html.escape('\n'.join(lines))+'</pre></html>'
    (OUT/'comparison.html').write_text(page,encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':main()
