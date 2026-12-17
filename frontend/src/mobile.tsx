import { go } from './api';

declare global {
  interface Window {
    kstoluCook?: { postMessage: (recipe: string) => void };
    kstoluServer?: { postMessage: (action: string) => void };
    kstoluBack?: () => boolean;
    webkit?: { messageHandlers?: { cook?: { postMessage: (recipe: object) => void } } };
  }
}

export function ServerButton() {
  const server = window.kstoluServer;
  if (!server) return null;
  return (
    <button className="text-button full" type="button" onClick={() => server.postMessage('choose')}>
      Сменить сервер
    </button>
  );
}

export function cookingHandler() {
  const ios = window.webkit?.messageHandlers?.cook;
  const android = window.kstoluCook;
  if (location.protocol === 'kstolu:' && ios) return (recipe: object) => ios.postMessage(recipe);
  if (android) return (recipe: object) => android.postMessage(JSON.stringify(recipe));
}

// Use the same dismissal and parent routes as the visible controls.
if (window.kstoluCook) {
  window.kstoluBack = () => {
    const back = document.querySelector<HTMLButtonElement>(
      '.questionnaire-navigation button, .page-header [aria-label="Назад"]',
    );
    const modal = document.querySelector<HTMLButtonElement>('dialog[open] [aria-label="Закрыть"]');
    if (modal) modal.click();
    else if (back && back.getClientRects().length) back.click();
    else if (document.querySelector('.bottom-nav') && !location.hash.startsWith('#/chat')) go('/chat');
    else return false;
    return true;
  };
}
