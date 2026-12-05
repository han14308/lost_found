"""Export the latest 50 web labels with matching numbered image files."""
import hashlib
import json
import shutil
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

BASE = Path(__file__).resolve().parent / 'data' / 'selected50'


def main():
    source = BASE / 'dataset50'
    output = BASE / 'numbered50'
    output.mkdir(exist_ok=False)
    (output / 'images').mkdir()
    records = json.loads((source / 'dataset.json').read_text(encoding='utf-8'))
    by_id = {row['id']: row for row in records}
    with closing(sqlite3.connect((source / 'catalog.sqlite3').as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        current = db.execute('SELECT o.item_id, a.annotation_json FROM selection_order o JOIN item_annotations a ON a.item_id=o.item_id ORDER BY o.position').fetchall()
    assert len(current) == len(by_id) == 50
    labels = []
    for number, (item_id, annotation_json) in enumerate(current, 1):
        record = by_id[item_id]
        original = (source / record['image_path']).resolve()
        assert original.is_relative_to((source / 'images').resolve())
        filename = f'{number}{original.suffix.lower()}'
        target = output / 'images' / filename
        shutil.copy2(original, target)
        assert hashlib.sha256(target.read_bytes()).hexdigest() == record['sha256']
        labels.append({'image_name': filename, **json.loads(annotation_json)})
    (output / 'annotations.json').write_text(json.dumps(labels, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    assert len(list((output / 'images').iterdir())) == 50
    assert all((output / 'images' / row['image_name']).is_file() for row in labels)
    archive = BASE / 'numbered50.zip'
    with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED) as zipped:
        for path in sorted(output.rglob('*')):
            if path.is_file():
                zipped.write(path, path.relative_to(BASE))
    with zipfile.ZipFile(archive) as zipped:
        assert zipped.testzip() is None
        assert len(zipped.namelist()) == 51
    print(json.dumps({'images': len(labels), 'zip': str(archive), 'json': str(output / 'annotations.json'), 'first_image': labels[0]['image_name'], 'last_image': labels[-1]['image_name']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
