"""Only show explicitly requested images referenced by a relevant source page."""
from ..answer_policy import image_terms
from .web import read_page,safe_url

def verified_images(query,candidates,hits,reader=None):
    terms=image_terms(query)
    if not terms:return []
    reader=reader or read_page
    sources={hit.get('url'):hit for hit in hits};pages={};accepted=[]
    for candidate in candidates[:6]:
        if not isinstance(candidate,dict):continue
        try:source=safe_url(candidate.get('source_url'));image=safe_url(candidate.get('image_url'))
        except ValueError:continue
        if source not in sources:continue
        metadata=(candidate.get('title','')+' '+sources[source].get('title','')+' '+sources[source].get('snippet','')).casefold()
        if not all(term in metadata for term in terms):continue
        if source not in pages:
            if len(pages)>=3:break
            try:pages[source]=reader(source)
            except Exception:pages[source]=None
        page=pages[source]
        if not page or page.get('snippet_only'):continue
        if image not in page.get('image_urls',[]):continue
        content=(page.get('title','')+' '+page.get('text','')).casefold()
        if not all(term in content for term in terms):continue
        accepted.append(dict(candidate,query=query,source_verified=True,
                             association='Kaynak sayfada görsel bağlantısı ve sorgu bağlamı doğrulandı; görsel içeriği analiz edilmedi.'))
        if len(accepted)==3:break
    return accepted
