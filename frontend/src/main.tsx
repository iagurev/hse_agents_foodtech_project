import { StrictMode, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  BookOpen,
  CalendarDays,
  Leaf,
  MessageCircle,
  Settings as SettingsIcon,
  ShoppingBag,
} from 'lucide-react';
import '@fontsource/manrope/400.css';
import '@fontsource/manrope/500.css';
import '@fontsource/manrope/600.css';
import '@fontsource/manrope/700.css';
import '@fontsource/manrope/800.css';
import { api, ApiError, errorText, go } from './api';
import type { Me, ChatDraft, ObjectReference } from './api';
import { Auth, Settings } from './screens/Profile';
import { ServerButton } from './mobile';
import { ChatScreen } from './screens/Chat';
import { Inventory } from './screens/Inventory';
import { Collections } from './screens/Collections';
import { CartDetail } from './screens/CartDetail';
import { PlanDetail } from './screens/PlanDetail';
import { RecipeDetail } from './screens/RecipeDetail';
import { ErrorNote, Loading } from './components/ui';
import { positiveNumber } from './preview';
import './styles/styles.css';
import './styles/forms.css';
import './styles/chat.css';
import './styles/objects.css';

function App() {
  const [me, setMe] = useState<Me | null>();
  const [error, setError] = useState('');
  const [draft, setDraft] = useState<ChatDraft>({ text: '', references: [] });
  const [route, setRoute] = useState(location.hash.slice(1) || '/chat');
  async function load() {
    setError('');
    try {
      setMe(await api<Me>('/me'));
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setMe(null);
      else setError(errorText(e));
    }
  }
  useEffect(() => {
    void load();
    const changed = () => setRoute(location.hash.slice(1) || '/chat');
    addEventListener('hashchange', changed);
    return () => removeEventListener('hashchange', changed);
  }, []);
  useEffect(() => {
    const viewport = window.visualViewport;
    const update = () => {
      document.documentElement.style.setProperty('--app-height', `${viewport?.height ?? innerHeight}px`);
    };
    update();
    viewport?.addEventListener('resize', update);
    return () => viewport?.removeEventListener('resize', update);
  }, []);
  function discuss(text: string, references: ObjectReference[] = []) {
    setDraft({ text, references });
    go('/chat');
  }
  const [pathname, query] = route.split('?');
  const params = new URLSearchParams(query);
  const from = params.get('from');
  const back = from?.startsWith('/') && !from.startsWith('//') ? from : undefined;
  const [section, id] = pathname.slice(1).split('/');
  const detail = ['plan', 'cart', 'recipe', 'settings', 'inventory'].includes(section);
  const active =
    section === 'plan'
      ? 'plans'
      : section === 'cart' || section === 'inventory'
        ? 'carts'
        : section === 'recipe'
          ? 'recipes'
          : section;
  return (
    <div className="app-shell">
      {me === undefined ? (
        <>
          {error ? (
            <div className="page-content connection-error">
              {window.kstoluServer && (
                <div className="section-intro">
                  <div className="brand">
                    <Leaf size={25} strokeWidth={1.7} />
                    <span>к столу</span>
                  </div>
                  <h1>Подключение к серверу</h1>
                  <p>Текущий адрес — {location.origin}</p>
                  {location.hostname === 'localhost' && (
                    <p>Для запуска по Wi-Fi укажите адрес компьютера, на котором работает «К столу».</p>
                  )}
                </div>
              )}
              <ErrorNote text={error} />
              <button className="secondary full" onClick={() => void load()}>
                Повторить
              </button>
              <ServerButton />
            </div>
          ) : (
            <Loading />
          )}
        </>
      ) : !me ? (
        <Auth
          done={(user) => {
            setMe(user);
            go('/chat');
          }}
        />
      ) : (
        <>
          {!detail && (
            <header className="app-header">
              <a className="brand" href="#/chat">
                <Leaf size={25} strokeWidth={1.7} />
                <span>к столу</span>
              </a>
              <button className="icon-button" aria-label="Настройки" onClick={() => go('/settings')}>
                <SettingsIcon size={21} />
              </button>
            </header>
          )}
          <main
            className={`app-main ${section === 'chat' || !section ? 'chat-main' : ''}`}
            key={me.user_id}
            onScroll={(event) =>
              sessionStorage.setItem(`scroll:#${route}`, String(event.currentTarget.scrollTop))
            }
          >
            {(section === 'chat' || !section) && (
              <ChatScreen
                selectedChat={params.get('chat')}
                userId={me.user_id}
                draft={draft}
                setDraft={setDraft}
              />
            )}
            {['plans', 'recipes', 'carts'].includes(section) && (
              <Collections kind={section as 'plans' | 'recipes' | 'carts'} discuss={discuss} />
            )}
            {section === 'plan' && id && (
              <PlanDetail key={id} id={id} back={back || '/plans'} discuss={discuss} />
            )}
            {section === 'recipe' && id && (
              <RecipeDetail
                key={id}
                id={id}
                back={back || '/recipes'}
                discuss={discuss}
                servings={positiveNumber(params.get('servings') || '1') ?? 1}
              />
            )}
            {section === 'inventory' && <Inventory />}
            {section === 'cart' && id && (
              <CartDetail key={id} id={id} back={back || '/carts'} discuss={discuss} />
            )}
            {section === 'settings' && (
              <Settings
                me={me}
                update={setMe}
                logout={() => {
                  setMe(null);
                  setDraft({ text: '', references: [] });
                  go('/chat');
                }}
              />
            )}
          </main>
          <nav className="bottom-nav" aria-label="Основная навигация">
            {[
              { key: 'chat', label: 'Чат', icon: MessageCircle },
              { key: 'plans', label: 'Планы', icon: CalendarDays },
              { key: 'recipes', label: 'Рецепты', icon: BookOpen },
              { key: 'carts', label: 'Покупки', icon: ShoppingBag },
            ].map((tab) => (
              <a
                key={tab.key}
                className={active === tab.key ? 'active' : ''}
                href={`#/${tab.key}`}
                aria-current={active === tab.key ? 'page' : undefined}
              >
                <span>
                  <tab.icon size={22} strokeWidth={active === tab.key ? 2 : 1.6} />
                </span>
                {tab.label}
              </a>
            ))}
          </nav>
        </>
      )}
    </div>
  );
}
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
