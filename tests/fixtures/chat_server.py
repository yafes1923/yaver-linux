import json
import sys
import time


def output(data):
    print(json.dumps(data, ensure_ascii=False), flush=True)


if '--version' in sys.argv:
    print('codex-cli 0.166.0')
    raise SystemExit()

count = 0
for line in sys.stdin:
    request = json.loads(line)
    if 'id' not in request:
        continue
    method = request['method']
    result = {}
    if method == 'initialize':
        result = {'codexHome': '/state'}
    elif method == 'account/read':
        result = {'account': {'type': 'chatgpt'}}
    elif method == 'model/list':
        result = {'data': [{'id': 'fixture', 'isDefault': True}]}
    elif method == 'thread/start':
        count += 1
        result = {'thread': {'id': str(count), 'ephemeral': True}}
    elif method == 'turn/start':
        result = {'turn': {'id': str(count)}}
    output({'id': request['id'], 'result': result})
    if method == 'turn/start':
        output({'method': 'turn/started', 'params': {'turn': {'id': str(count)}}})
        answer = ('**Türkçe denetim yanıtı**\n\n- Birinci açıklama.\n- İkinci açıklama.\n\n'
                  '[Kaynak](https://news.example.org/haber)\n\n```sh\nprintf test-only\n```\n\n' +
                  'Uzun paragraf için seçilebilir metin ve satır kaydırma denemesi. ' * 15)
        incoming=' '.join(i.get('text','') for i in request.get('params',{}).get('input',[]))
        if 'ARAŞTIRMA_KARARI_V1' in incoming:
            if '"question": "/ara fixture' in incoming:
                answer=json.dumps({'route':'research','query':'fixture source','time':'none','risk':'general',
                                   'focus':{'need':'explanation','dimensions':['kaynak içeriği']}},ensure_ascii=False)
            else:answer=json.dumps({'route':'local','answer':answer},ensure_ascii=False)
        elif 'ARAŞTIRMA_KANIT_V1' in incoming:
            data=json.loads(incoming.rsplit('\n',1)[1])
            source=data['WEB_VERİSİ'][0]
            answer=answer.replace('[Kaynak](https://news.example.org/haber)\n\n','')[:900]
            answer=json.dumps({'claims':[{'id':'C1','text':answer,'support':[source['id']+'.1']}]},ensure_ascii=False)
        elif 'ARAŞTIRMA_DENETİM_V1' in incoming:
            answer=json.dumps({'answers_question':True,'supported':['C1'],'contradicted':[],'irrelevant':[],'insufficient':[],
                               'coverage':[{'status':'answered','basis':'direct','claims':['C1']}]})
        for offset in range(0, len(answer), 50):
            output({'method': 'item/agentMessage/delta', 'params': {'delta': answer[offset:offset+50]}})
            time.sleep(.002)
        output({'method': 'turn/completed', 'params': {'turn': {'id': str(count), 'status': 'completed'}}})
