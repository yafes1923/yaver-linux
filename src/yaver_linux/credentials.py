"""Secret Service via installed secret-tool. Secrets never enter argv/files/logs."""
import os
from pathlib import Path
import shutil
import subprocess

SERVICES=('brave-search','serper-search','exa-search','tavily-search','openai-stt','openai-api','openrouter-free','artificial-analysis','abuse-ch','guardian-integrity','google-cloud-tts')


def isolate_profile(profile: Path) -> None:
    """Set before any workers start. JsonWorker inherits the same namespace."""
    os.environ["YAVER_ISOLATED_PROFILE"] = str(profile.resolve())


def isolated_provider_home() -> Path | None:
    profile = os.environ.get("YAVER_ISOLATED_PROFILE")
    if not profile:
        return None
    root = Path(profile).resolve()
    home = root / "provider-home"
    if home.is_symlink() or (home / ".gemini").is_symlink() or home == Path.home().resolve():
        raise RuntimeError("Yalıtılmış sağlayıcı dizini güvenli değil.")
    (home / ".gemini").mkdir(mode=0o700, parents=True, exist_ok=True)
    return home


class SecretStore:
    def __init__(self,runner=None): self.runner=runner or subprocess.run

    def _run(self,service,operation,secret=None,application_override=None):
        if service not in SERVICES: raise ValueError('Bilinmeyen kimlik bilgisi hizmeti.')
        tool=shutil.which('secret-tool')
        if not tool: raise ValueError('Güvenli kimlik deposu aracı bulunamadı; anahtar dosyaya kaydedilmedi.')
        args=[tool,operation]
        if operation=='store': args+=['--label=Yaver Linux '+service]
        application = application_override or 'yaver-linux'
        profile = os.environ.get('YAVER_ISOLATED_PROFILE')
        if profile and not application_override:
            from .desktop_startup import profile_id
            application += '-' + profile_id(Path(profile))
        args+=['application',application,'service',service]
        try:
            result=self.runner(args,input=secret,capture_output=True,text=True,timeout=8,check=False)
        except (OSError,subprocess.TimeoutExpired):
            raise ValueError('Güvenli kimlik deposuna erişilemedi; düz metin yedeği kullanılmadı.') from None
        if result.returncode!=0:
            if operation=='lookup' and result.returncode==1 and not result.stderr.strip(): return ''
            raise ValueError('Güvenli kimlik deposu işlemi tamamlanamadı.')
        if operation=='lookup':
            value=result.stdout.strip()
            if value and (not 8<=len(value)<=512 or any(c.isspace() for c in value)):
                raise ValueError('Güvenli depodaki anahtar biçimi geçersiz.')
            return value
        return ''

    def get(self,service):
        value = self._run(service,'lookup')
        if not value and not os.environ.get('YAVER_ISOLATED_PROFILE'):
            try:
                value = self._run(service,'lookup',application_override='jarvis-linux')
            except ValueError:
                value = ''
        return value
    def store(self,service,secret):
        if not isinstance(secret,str) or not 8<=len(secret)<=512 or any(c.isspace() for c in secret):
            raise ValueError('Anahtar biçimi geçersiz; kaydedilmedi.')
        self._run(service,'store',secret)
    def clear(self,service): self._run(service,'clear')
