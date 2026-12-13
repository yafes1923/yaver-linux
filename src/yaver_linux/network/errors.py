"""Public error categories; remote bodies/keys never become diagnostics."""
class ResearchError(ValueError):
    def __init__(self,code,message,status=None,retry_after=0):
        super().__init__(message);self.code=code;self.status=status;self.retry_after=retry_after

def category(error):
    if isinstance(error,ResearchError):return error.code
    s=str(error).casefold()
    for code,terms in [
        ('auth',('401','anahtarı eklenmedi')),
        ('forbidden',('403',)),
        ('quota',('kota','bütçe','uygulama istek sınırı')),
        ('rate_limit',('429','hız sınır')),
        ('timeout',('zaman aşım','zamanında')),
        ('dns',('dns','çözümlenemedi')),
        ('tls',('tls','sertifika')),
        ('robots',('robots.txt','otomatik erişim koşulları','daha uzun erişim aralığı')),
        ('restricted',('içerik kullanım kısıtı',)),
        ('unsupported_content_type',('yalnızca html veya düz metin','sıkıştırılmış web yanıtı')),
        ('insufficient_content',('okunabilir içeriği yetersiz',)),
        ('too_large',('boyut sınırını aştı',)),
        ('too_many_redirects',('çok fazla yönlendirme',)),
        ('not_found',('http 404','http 410')),
        ('server',('http 500','http 502','http 503','http 504')),
        ('http',('http 4','http 5')),
        ('empty',('okunabilir sonuç','sonuç bulunamadı')),
        ('invalid_response',('json','yanıt biçimi','yapısı geçersiz','listesi geçersiz')),
    ]:
        if any(t in s for t in terms):return code
    return 'network' if isinstance(error,OSError) else 'provider'
