# -*- coding: utf-8 -*-
"""공식 HDHomerun 의 채널 선택을 hdhomerun_ff 로 한 번 옮긴다.

공식 플러그인의 채널 탭에서 '사용' 을 켜 둔 채널을 읽어, hdhomerun_ff 의
같은 채널만 사용으로 켜고 나머지는 끈다. 채널 번호·이름·주소는 건드리지
않는다(ff 의 guide_number 는 기기 번호라서 덮어쓰면 재생이 깨진다).

공식 플러그인을 지우기 전에 한 번만 실행하면, 지금 쓰는 채널 구성이
ff 로 그대로 넘어온다.

사용:
    docker exec -it ff python3 /data/plugins/hdhomerun_ff/tools/import_official_channels.py
    docker exec -it ff python3 /data/plugins/hdhomerun_ff/tools/import_official_channels.py --apply

옵션:
    --apply           실제로 DB 를 고친다 (기본은 미리보기)
    --groups          공식 채널의 그룹 이름도 ff 에 수동 그룹으로 복사한다
    --only-enable     켜기만 하고 아무것도 끄지 않는다 (안전 모드)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time

OFFICIAL_DB = os.environ.get('HDHOMERUN_DB', '/data/db/hdhomerun.db')
FF_DB = os.environ.get('HDHOMERUN_FF_DB', '/data/db/hdhomerun_ff.db')
OFFICIAL_TABLE = 'hdhomerun_channel'
FF_TABLE = 'hdhomerun_ff_channel'


def norm(value):
    """채널 이름 비교용: 대괄호/괄호 설명, 공백, 기호를 제거한다."""
    text = str(value or '').strip().upper()
    text = re.sub(r'\(.*?\)|\[.*?\]', '', text)
    return re.sub(r'[\s\-_./·:+]+', '', text)


def connect(path):
    if not os.path.isfile(path):
        raise SystemExit(f'[안내] 파일이 없습니다: {path}')
    connection = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def table_columns(connection, table):
    try:
        return [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')]
    except sqlite3.Error:
        return []


def read_official(path):
    connection = connect(path)
    try:
        columns = table_columns(connection, OFFICIAL_TABLE)
        if not columns:
            raise SystemExit(f'[안내] {path} 에 {OFFICIAL_TABLE} 표가 없습니다. 공식 플러그인이 설치되어 있는지 확인하세요.')
        wanted = ['id', 'scan_name', 'for_epg_name', 'match_epg_name', 'use', 'ch_number', 'group_name']
        selected = [column for column in wanted if column in columns]
        order = 'ch_number, id' if 'ch_number' in columns else 'id'
        rows = connection.execute(
            f'SELECT {", ".join(selected)} FROM "{OFFICIAL_TABLE}" ORDER BY {order}').fetchall()
    finally:
        connection.close()
    result = []
    for row in rows:
        item = dict(row)
        name = (item.get('scan_name') or item.get('for_epg_name') or '').strip()
        item['name'] = name
        item['used'] = str(item.get('use')).strip().lower() in {'1', 'true', 'yes', 'on'} or item.get('use') is True
        if name:
            result.append(item)
    return result


def ff_device_id(path):
    try:
        connection = connect(path)
    except sqlite3.Error:
        return ''
    try:
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE '%setting%'")]
        for table in tables:
            columns = table_columns(connection, table)
            if not {'key', 'value'} <= set(columns):
                continue
            row = connection.execute(
                f'SELECT value FROM "{table}" WHERE key = ?', ('basic_hdhomerun_device_id',)).fetchone()
            if row and row[0]:
                return str(row[0]).strip()
    finally:
        connection.close()
    return ''


def read_ff(path, device_id):
    connection = connect(path)
    try:
        columns = table_columns(connection, FF_TABLE)
        if not columns:
            raise SystemExit(f'[안내] {path} 에 {FF_TABLE} 표가 없습니다. hdhomerun_ff 를 먼저 실행하세요.')
        wanted = ['channel_id', 'device_id', 'guide_number', 'name', 'name_override', 'epg_channel_name',
                  'group_name', 'manual_group_name', 'enabled', 'selected', 'source_url', 'raw_data']
        selected = [column for column in wanted if column in columns]
        rows = connection.execute(
            f'SELECT {", ".join(selected)} FROM "{FF_TABLE}" '
            'ORDER BY CAST(guide_number AS REAL), guide_number, name').fetchall()
    finally:
        connection.close()
    result = []
    for row in rows:
        item = dict(row)
        if device_id and str(item.get('device_id') or '').strip() != device_id:
            continue
        result.append(item)
    return result


def match_channels(official_rows, ff_rows):
    """이름 → 채널 표. 같은 이름이 여럿이면 확실한 경우에만 연결한다."""
    index = {}
    for row in ff_rows:
        keys = {norm(row.get('name')), norm(row.get('name_override')), norm(row.get('epg_channel_name'))}
        for key in keys:
            if key:
                index.setdefault(key, []).append(row)
    exact, fuzzy, missing = [], [], []
    for row in official_rows:
        key = norm(row.get('name'))
        candidates = index.get(key, [])
        if len(candidates) == 1:
            exact.append((row, candidates[0]))
            continue
        if len(candidates) > 1:
            missing.append((row, f'같은 이름 {len(candidates)}개'))
            continue
        # 약칭: 한쪽이 다른 쪽을 포함하는 경우 (예: tvN스토리 / tvN STORY 는 norm 이 같다)
        loose = [ff for ff in ff_rows
                 if key and (key in norm(ff.get('name')) or norm(ff.get('name')) in key)]
        if len(loose) == 1:
            fuzzy.append((row, loose[0]))
        else:
            missing.append((row, '이름 미일치'))
    return exact, fuzzy, missing


def backup(path):
    stamp = time.strftime('%Y%m%d_%H%M%S')
    target = f'{path}.bak_{stamp}'
    index = 1
    while os.path.exists(target):
        target = f'{path}.bak_{stamp}_{index}'
        index += 1
    with sqlite3.connect(path) as source, sqlite3.connect(target) as destination:
        source.backup(destination)
    return target


def apply_changes(path, matched_rows, all_rows, only_enable, groups):
    keep = {str(ff.get('channel_id')) for _, ff in matched_rows}
    timestamp = time.strftime('%Y-%m-%d %H:%M:%S')
    changed = 0
    with sqlite3.connect(path) as connection:
        for row in all_rows:
            channel_id = str(row.get('channel_id'))
            if channel_id in keep:
                cursor = connection.execute(
                    f'UPDATE "{FF_TABLE}" SET enabled = 1, selected = 1, updated_time = ? '
                    'WHERE channel_id = ? AND source_url <> ""', (timestamp, channel_id))
                changed += cursor.rowcount
                continue
            if only_enable:
                continue
            cursor = connection.execute(
                f'UPDATE "{FF_TABLE}" SET enabled = 0, selected = 0, updated_time = ? '
                'WHERE channel_id = ? AND (enabled <> 0 OR selected IS NULL OR selected <> 0)',
                (timestamp, channel_id))
            changed += cursor.rowcount
        if groups:
            for official, ff in matched_rows:
                group = str(official.get('group_name') or '').strip()
                if not group:
                    continue
                connection.execute(
                    f'UPDATE "{FF_TABLE}" SET manual_group_name = ?, updated_time = ? WHERE channel_id = ?',
                    (group, timestamp, str(ff.get('channel_id'))))
        connection.commit()
    return changed


def main(argv=None):
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--groups', action='store_true')
    parser.add_argument('--only-enable', action='store_true', dest='only_enable')
    args = parser.parse_args(argv)

    official = read_official(OFFICIAL_DB)
    used = [row for row in official if row.get('used')]
    device_id = ff_device_id(FF_DB)
    ff_rows = read_ff(FF_DB, device_id)

    print(f'공식 채널     : {OFFICIAL_DB} · 전체 {len(official)}개 · 사용 {len(used)}개')
    print(f'ff 채널       : {FF_DB} · {len(ff_rows)}개' + (f' (장비 {device_id})' if device_id else ''))
    if not used:
        print('\n[안내] 공식 플러그인에서 사용으로 선택한 채널이 없습니다.')
    if not ff_rows:
        print('\n[안내] hdhomerun_ff 에 채널이 없습니다. 장비 / 채널에서 lineup 을 먼저 가져오세요.')
        return 1

    exact, fuzzy, missing = match_channels(used, ff_rows)
    matched = [*exact, *fuzzy]
    keep_ids = {str(ff.get('channel_id')) for _, ff in matched}
    print(f'\n연결 가능     : {len(matched)}개 (이름 일치 {len(exact)} · 약칭 {len(fuzzy)})')
    print(f'연결 못 함    : {len(missing)}개')
    print(f'사용 유지     : {len(keep_ids)}개 / 중단 예정 {len(ff_rows) - len(keep_ids)}개'
          + (' (--only-enable 이라 중단하지 않음)' if args.only_enable else ''))

    for row in fuzzy[:10]:
        print(f'  ≈ {row[0].get("name")}  ->  {row[1].get("name")}')
    if len(fuzzy) > 10:
        print(f'  ≈ ... 외 {len(fuzzy) - 10}개')
    if missing:
        print('\n[주의] 아래 공식 채널은 ff 에서 이름을 찾지 못했습니다. ff 에서 직접 켜세요.')
        for row, reason in missing[:30]:
            print(f'  ! {row.get("name")} ({reason})')
        if len(missing) > 30:
            print(f'  ! ... 외 {len(missing) - 30}개')

    if not args.apply:
        print('\n[미리보기] DB 를 바꾸지 않았습니다. 적용하려면 --apply 를 붙여 실행하세요.')
        return 0

    print(f'\n백업: {backup(FF_DB)}')
    changed = apply_changes(FF_DB, matched, ff_rows, args.only_enable, args.groups)
    print(f'적용 완료: {changed}개 채널 갱신')
    print('다음: ff 화면을 새로 고친 뒤 [EPG 채널 자동 연결] 을 한 번 실행하세요.')
    return 0


if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    sys.exit(main())
