"""Queued SQLite operations owned exclusively by one worker thread."""
import time
from PySide6.QtCore import QObject, QThread, Signal, Slot, Property
from .memory_store import MemoryStore, MemoryError


WORK_S = 2.0


def _limit(db) -> None:
    """Ends a query that computes for too long. Its own computing time counts, not the clock: on a busy computer the clock ended the
    listing after a turn was already written, and the chat reported a broken database (2026-12-22)."""
    end = time.thread_time() + WORK_S
    db.set_progress_handler(lambda: int(time.thread_time() > end), 10000)


class MemoryWorker(QObject):
    done = Signal(int, dict)

    def __init__(self, directory):
        super().__init__()
        self.directory, self.store = directory, None

    @Slot(int, dict)
    def execute(self, ident, request):
        try:
            if self.store is None: self.store = MemoryStore(self.directory)
            s, op = self.store, request['op']
            _limit(s.db)
            result = {}
            if op == 'configure': s.configure(request['enabled'],request['history'],request['voice'])
            elif op == 'save_memory': result['id'] = s.save_memory(request['text'],request.get('id',''))
            elif op == 'delete_memory': s.delete_memory(request['id'])
            elif op == 'review_quarantined':
                result['review'] = s.review_quarantined_memory(
                    request['id'],
                    action=request.get('action', 'delete'),
                    corrected_text=request.get('text', ''),
                )
            elif op == 'clear_memories':
                s.clear_memories(request.get('revision'))
                result['cleared']=True
            elif op == 'clear_conversations':
                s.clear_conversations(request.get('revision'))
                result['cleared_history']=True
            elif op == 'append':
                result['saved'] = s.append_turn(request['conversation'], request['messages'], active_id=request.get('active_conversation', ''))
                if s.last_pruned:
                    result['pruned'] = list(s.last_pruned)
            elif op == 'begin_turn':
                result['saved'] = s.begin_turn(request['conversation'], request['messages'], active_id=request.get('active_conversation', ''))
                if s.last_pruned:
                    result['pruned'] = list(s.last_pruned)
            elif op == 'finish_turn':
                result['saved'] = s.finish_turn(request['conversation'], request['turn'], request['messages'], active_id=request.get('active_conversation', ''))
                if s.last_pruned:
                    result['pruned'] = list(s.last_pruned)
            elif op == 'discard_turn':
                result['saved'] = s.discard_turn(request['conversation'], request['turn'])
            elif op == 'complete_operation':
                result['saved']=s.complete_operation(request['conversation'],request['turn'],request['text'],request['status'])
            elif op == 'prune_conversations':
                result['pruned'] = s.prune_conversations(active_id=request.get('active_conversation', ''))
            elif op == 'copy_conversation':
                result['full_texts'] = s.conversation_full_texts(request['id'], request['message_ids'])
            elif op == 'open': result['messages'] = s.open_conversation(request['id'])
            elif op == 'recall':
                topic_terms = [str(t).strip() for t in (request.get('topic_terms') or ()) if str(t).strip()]
                raw_query = str(request.get('raw_query') or '').strip()
                all_notes = s.memories()
                result['profile'] = all_notes
                result['profile_count'] = s.memory_scope()['count']
                result['topic_terms'] = topic_terms
                if topic_terms:
                    from .memory_store import fold
                    matched_notes = []
                    for row in all_notes:
                        nf = fold(row.get('text', ''))
                        if any(term in nf for term in topic_terms):
                            matched_notes.append(row)
                    result['topic_notes'] = matched_notes
                    # Also search non-deleted past conversation records via s.context() (strictly anti-resurrection safe!)
                    related_hist = []
                    if raw_query and s.settings().get('enabled', True):
                        ctx_rows = s.context(raw_query, str(request.get('conversation') or ''))
                        for cr in ctx_rows:
                            if cr.get('type') == 'related_history':
                                cf = fold(cr.get('text', ''))
                                if any(term in cf for term in topic_terms):
                                    related_hist.append(cr)
                    result['topic_history'] = related_hist[:4]
            elif op == 'delete_conversation': s.delete_conversation(request['id'])
            elif op == 'prepare':
                note = request.get('note')
                if request.get('forget'):
                    result['forgotten']=s.forget(request['forget'],request.get('id',''))
                elif note:
                    if request.get('voice') and not s.settings()['voice']:
                        raise MemoryError('Ses metni saklama izni kapalı; hafıza notu kaydedilmedi.')
                    saved=s.remember(note,automatic=request.get('automatic',False),voice=request.get('voice',False))
                    result['memory_id']=saved['ids'][0] if len(saved['ids'])==1 else ''
                    result['saved_notes']=saved['texts']
                    result['memory_changed']=saved['changed']
                    result['memory_updated']=saved.get('updated',False)
                    result['remembered'] = True
                else:
                    front = request.get('front_app')  # asked here, off the interface thread
                    result['context'] = s.context(request['query'],request['conversation'],app=front() if callable(front) else '')
            elif op != 'refresh': raise MemoryError('Bilinmeyen hafıza işlemi.')
            _limit(s.db)  # the lists have a time of their own: what was asked for is done
            result.update(scope=s.memory_scope(),history_scope=s.history_scope(),settings=s.settings(), memories=s.memories(request.get('memoryQuery',''),request.get('memoryOffset',0)),
                          conversations=s.conversations(request.get('historyQuery',''),request.get('historyOffset',0)),
                          latest_conversation=s.latest_conversation())
        except MemoryError as exc:
            result = {'error': str(exc)}
            if self.store and request.get('op') in ('save_memory','prepare','delete_memory','delete_conversation','clear_memories','clear_conversations','append','begin_turn','finish_turn','discard_turn','prune_conversations'):
                try:result.update(scope=self.store.memory_scope(),history_scope=self.store.history_scope(),settings=self.store.settings(),memories=self.store.memories(),conversations=self.store.conversations())
                except Exception:pass
        except Exception:
            # No exception text, SQL, paths, parameters or personal contents in logs/UI.
            result = {'error': 'Hafıza veritabanına erişilemedi. Disk alanını ve dosya izinlerini kontrol et. Mevcut dosya silinmedi.'}
        self.done.emit(ident,result)

    @Slot()
    def close(self):
        try:
            if self.store:
                self.store.close()
        except Exception:
            pass
        finally:
            self.store = None
            thr = self.thread()
            if thr is not None:
                thr.quit()


class MemoryService(QObject):
    changed = Signal()
    result = Signal(int, dict)
    contextInvalidated = Signal()
    command = Signal(int, dict)
    shutdown = Signal()

    def __init__(self, directory, parent=None):
        super().__init__(parent)
        self._ready = False
        self._settings = {'enabled':False,'history':False,'voice':False}
        self._memories, self._conversations = [], []
        self._latest = {}
        self._status = 'Hafıza hazırlanıyor…'
        self._pending, self.sequence = set(), 0
        self.memory_query = self.history_query = ''
        self.memory_offset = self.history_offset = 0
        self._closed = False
        self._scope={'count':0,'revision':''}
        self._history_scope={'count':0,'active':0,'archived':0,'messages':0,'revision':''}
        self.thread = QThread(self)
        self.worker = MemoryWorker(directory)
        self.worker.moveToThread(self.thread)
        self.command.connect(self.worker.execute)
        self.shutdown.connect(self.worker.close)
        self.worker.done.connect(self._done)
        self.thread.finished.connect(self.worker.deleteLater)
        self.thread.start()
        self.request({'op':'refresh'})

    @Property(bool, notify=changed)
    def ready(self): return self._ready
    @Property(bool, notify=changed)
    def busy(self): return bool(self._pending)
    @Property(bool, notify=changed)
    def enabled(self): return self._settings['enabled'] and self._ready
    @Property(bool, notify=changed)
    def historyEnabled(self): return self._ready and self._settings['history'] and (self._settings.get('separate',False) or self._settings['enabled'])
    @Property(bool, notify=changed)
    def voiceEnabled(self): return self._settings['voice']
    @Property(str, notify=changed)
    def status(self): return self._status
    @Property('QVariantList', notify=changed)
    def memories(self): return self._memories
    @Property(str,notify=changed)
    def memoryQuery(self):return self.memory_query
    @Property(int,notify=changed)
    def memoryCount(self):return self._scope['count']
    @Property(str,notify=changed)
    def memoryRevision(self):return self._scope['revision']
    @Property(int,notify=changed)
    def historyCount(self):return int(self._history_scope.get('active',self._history_scope.get('count',0)))
    @Property(int,notify=changed)
    def archivedHistoryCount(self):return int(self._history_scope.get('archived',0))
    @Property(int,notify=changed)
    def totalHistoryCount(self):return int(self._history_scope.get('count',0))
    @Property(int,constant=True)
    def maxConversations(self):return MemoryStore.MAX_CONVERSATIONS
    @Property(str,notify=changed)
    def historyRevision(self):return self._history_scope['revision']
    @Property('QVariantList', notify=changed)
    def conversations(self): return self._conversations
    @Property('QVariantMap', notify=changed)
    def latestConversation(self): return self._latest

    def request(self, data):
        if self._closed or len(self._pending) >= 32: return 0
        self.sequence += 1
        self._pending.add(self.sequence)
        self.command.emit(self.sequence,dict(data,memoryQuery=self.memory_query,historyQuery=self.history_query, memoryOffset=self.memory_offset, historyOffset=self.history_offset))
        self.changed.emit()
        return self.sequence

    def _done(self, ident, data):
        if self._closed: return
        self._pending.discard(ident)
        if 'error' in data:
            self._status = data['error']
            # Fail closed on any storage failure, while allowing an explicit retry.
            self._ready = 'settings' in data
            if self._ready:
                self._scope=data.get('scope',self._scope)
                self._history_scope=data.get('history_scope',self._history_scope)
                self._settings=data['settings'];self._memories=data['memories'];self._conversations=data['conversations']
                self._latest=data.get('latest_conversation',{})
        else:
            self._scope=data.get('scope',self._scope)
            self._history_scope=data.get('history_scope',self._history_scope)
            self._ready = True
            self._settings = data['settings']
            self._memories, self._conversations = data['memories'], data['conversations']
            self._latest = data.get('latest_conversation', {})
            self._status = 'Hafıza açık · kayıtlar yalnızca seçtiğin kapsamda kullanılır' if self.enabled else 'Uzun süreli hafıza ve arşiv bağlamı kapalı; geçmiş kaydı ayrı ayardır'
            if data.get('remembered'): self._status = 'İstediğin bilgi hafızaya kaydedildi.'
            elif data.get('cleared_history'): self._status = 'Bütün konuşma geçmişi silindi; kalıcı hafıza notları korunuyor.'
        self.changed.emit()
        self.result.emit(ident,data)
        if 'error' in data: self.contextInvalidated.emit()

    @Slot(bool, bool, bool)
    def configure(self, enabled, history, voice):
        # Synchronous revocation: pending context results cannot be used meanwhile.
        self._ready = False
        self.contextInvalidated.emit()
        self.request({'op':'configure','enabled':enabled,'history':history,'voice':voice})

    @Slot(str, str)
    def saveMemory(self, ident, text):
        self.contextInvalidated.emit()
        self.memory_query='';self.memory_offset=0
        self.request({'op':'save_memory','id':ident,'text':text})

    @Slot(str)
    def deleteMemory(self, ident):
        self.contextInvalidated.emit()
        self.request({'op':'delete_memory','id':ident})

    @Slot()
    def clearMemories(self):
        if not self.busy and self.ready and self.memoryCount==0:
            self._status='Zaten kayıtlı hafıza notu yok. Konuşma geçmişi korunuyor.'
            self.changed.emit();return
        self.contextInvalidated.emit()
        self.memory_query='';self.memory_offset=0
        self.request({'op':'clear_memories','revision':self._scope['revision']})

    @Slot()
    def clearConversations(self):
        if not self.busy and self.ready and self.totalHistoryCount==0:
            self._status='Zaten kayıtlı konuşma geçmişi yok. Kalıcı hafıza notları korunuyor.'
            self.changed.emit();return
        self.contextInvalidated.emit()
        self.history_query='';self.history_offset=0
        self.request({'op':'clear_conversations','revision':self._history_scope['revision']})

    @Slot(str)
    def searchMemories(self, query):
        self.memory_offset = 0
        self.memory_query = query[:240]
        self.request({'op':'refresh'})

    @Slot(str)
    def searchHistory(self, query):
        self.history_offset = 0
        self.history_query = query[:240]
        self.request({'op':'refresh'})

    @Slot(int)
    def memoryPage(self, step):
        if self.busy: return
        self.memory_offset = max(0, self.memory_offset + (100 if step > 0 else -100))
        self.request({'op':'refresh'})

    @Slot(int)
    def historyPage(self, step):
        if self.busy: return
        page = MemoryStore.MAX_CONVERSATIONS
        self.history_offset = max(0, self.history_offset + (page if step > 0 else -page))
        self.request({'op':'refresh'})

    @Slot()
    def refresh(self): self.request({'op':'refresh'})

    def close(self):
        if self._closed: return
        self._closed = True
        self.shutdown.emit()
        if not self.thread.wait(3000):
            self.thread.quit()
            if not self.thread.wait(2000):
                self.thread.terminate()
                self.thread.wait(500)
