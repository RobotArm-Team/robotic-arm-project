from src.control.sort_feed import Journal, target_log


def test_incremental_replay_and_removal(tmp_path):
    log = tmp_path / 'runs.log'
    lines = ['robot_agent 启动 port=5005 dry_run=True', '开始动作 白区单次分拣',
             '动作完成 白区单次分拣', 'robot_agent 启动 port=5005 dry_run=False',
             '开始动作 白区观察位', '动作完成 白区观察位', '开始动作 白区连续分拣']
    target_log(lines.append, dict(class_id='other', confidence=0.94, frame_id='83'),
               dict(frame_id='83', inference_ms=150))
    lines.append('白区抓取 xy=[-1, 255] 目标=[90, 30, 42, 40, 90]')
    def append(messages):
        with log.open('a', encoding='utf8') as stream:
            for m in messages:
                stream.write('2026-12-25 07:00:00 ' + m + '\n')
    append(lines)
    j = Journal()
    batch = j.read(log, 0)
    run, = batch['runs']
    assert run['status'] == 'EXECUTING'
    assert run['picks'][0]['target']['inference_ms'] == 150
    assert not j.read(log, batch['offset'])['runs']
    append(['分拣复核 已移走', '白区抓取 xy=[2, 240] 目标=[91, 29, 39, 42, 90]',
            '检测到空夹，返回观察位复核原目标', '动作失败 白区连续分拣 -> 抓取失败'])
    update = j.read(log, batch['offset'])
    result, = update['runs']
    assert result['id'] == run['id']
    assert result['code'] == 'GRAB_FAILED'
    assert [p['result'] for p in result['picks']] == ['REMOVED', 'EMPTY']
    assert result['picks'][1]['target'] is None
    assert Journal().read(log, 0) == update
    assert not Journal().read(log, update['offset'])['runs']


def test_incomplete_lines_are_not_final_results(tmp_path):
    log = tmp_path / 'runs.log'
    log.write_text('2026-12-25 07:00:00 robot_agent 启动 port=5005 dry_run=False\n'
                   '2026-12-25 07:00:02 开始动作 白区连续分拣\n'
                   '2026-12-25 07:01:00 动作完成 白区连续分拣', encoding='utf8')
    j = Journal()
    data = j.read(log, 0)
    assert data['runs'][0]['status'] == 'EXECUTING'
    with log.open('a', encoding='utf8') as stream:
        stream.write('\n')
    assert j.read(log, data['offset'])['runs'][0]['status'] == 'SUCCEEDED'
