import hashlib
import json
import shutil
import zipfile
from pathlib import Path
from jsonschema import Draft202012Validator

BASE = Path(__file__).resolve().parent / 'data' / 'selected50'
SOURCE = Path('C:/Users/Admin/Desktop/found-notice-photo-evaluation-reviewed.json')
ARCHIVE = Path('C:/Users/Admin/Downloads/found-notice-photo-evaluation-reviewed-photos.zip')
MAPPING = {'category':'대분류', 'sub_category':'소분류', 'item_name':'물품명', 'brand':'브랜드', 'material':'재질', 'shape':'형태', 'color':'색상', 'distinctive_features':'특이사항', 'has_personal_info':'개인정보포함'}

def main():
    existing = BASE / 'numbered50'
    output = BASE / 'merged87'
    labels = json.loads((existing / 'annotations.json').read_text(encoding='utf-8'))
    incoming = json.loads(SOURCE.read_text(encoding='utf-8-sig'))
    assert len(labels) == 50 and len(incoming) == 37
    schema = json.loads((BASE / 'dataset50' / 'annotation.schema.json').read_text(encoding='utf-8'))
    schema['title'] = '통합 사진 라벨 87개'
    schema['properties']['image_name'] = {'type':'string', 'pattern':r'^[1-9][0-9]*\.(jpg|jpeg|png|webp|heic)$'}
    schema['required'] = ['image_name', *MAPPING]
    schema['properties']['has_personal_info'] = {'type':['string','null'], 'enum':['있음','없음',None], 'description':'미입력인 경우 null. 없음으로 추정하지 않음.'}
    validator = Draft202012Validator(schema)
    output.mkdir(exist_ok=True)
    (output / 'images').mkdir(exist_ok=True)
    for index, label in enumerate(labels, 1):
        assert Path(label['image_name']).stem == str(index)
        shutil.copy2(existing / 'images' / label['image_name'], output / 'images' / label['image_name'])
    mapping = []
    with zipfile.ZipFile(ARCHIVE) as archive:
        names = {Path(n).name:n for n in archive.namelist() if not n.endswith('/')}
        assert len(names) == len(incoming)
        assert {r['사진'] for r in incoming} == set(names)
        for number, row in enumerate(incoming, 51):
            suffix = Path(row['사진']).suffix.lower()
            assert suffix in {'.jpg','.jpeg','.png','.webp','.heic'}
            filename = f'{number}{suffix}'
            (output / 'images' / filename).write_bytes(archive.read(names[row['사진']]))
            label = {'image_name':filename}
            for field, original in MAPPING.items():
                value = row[original]
                label[field] = ('확인 불가' if value is None and field != 'has_personal_info' else value)
            labels.append(label)
            mapping.append({'image_name':filename, 'original':row})
    for label in labels:
        validator.validate(label)
        assert (output / 'images' / label['image_name']).is_file()
    assert len(labels) == len(list((output / 'images').iterdir())) == 87
    def write(name, data):
        (output / name).write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    write('annotations.json', labels)
    write('annotation.schema.json', {'$schema':'https://json-schema.org/draft/2020-12/schema', 'type':'array', 'items':schema})
    write('imported_source_metadata.json', mapping)
    shutil.copy2(BASE / 'dataset50' / 'label_options.json', output / 'label_options.json')
    hashes = {}
    for label in labels:
        digest = hashlib.sha256((output / 'images' / label['image_name']).read_bytes()).hexdigest()
        hashes.setdefault(digest, []).append(label['image_name'])
    duplicates = [names for names in hashes.values() if len(names)>1]
    write('manifest.json', {'total':87, 'existing_range':[1,50], 'imported_range':[51,87], 'unknown_personal_info':[r['image_name'] for r in labels if r['has_personal_info'] is None], 'identical_image_groups':duplicates, 'notes':'기존 1~50 라벨 보존. 추가 자료는 JSON 순서로 번호 부여. 비어 있는 자유 입력값은 확인 불가, 개인정보 여부는 null로 보존. 외관상태와 사진품질은 imported_source_metadata.json에 보존.'})
    Draft202012Validator(json.loads((output / 'annotation.schema.json').read_text(encoding='utf-8'))).validate(labels)
    with zipfile.ZipFile(BASE / 'merged87.zip', 'x', zipfile.ZIP_DEFLATED) as archive:
        for file in output.rglob('*'):
            if file.is_file():
                archive.write(file, file.relative_to(BASE))
    with zipfile.ZipFile(BASE / 'merged87.zip') as archive:
        assert archive.testzip() is None
    print(json.dumps({'total':len(labels),'identical_image_groups':duplicates,'unknown_personal_info':sum(r['has_personal_info'] is None for r in labels)}, ensure_ascii=False))

if __name__ == '__main__':
    main()
