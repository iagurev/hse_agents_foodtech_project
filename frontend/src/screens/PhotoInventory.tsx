import { useEffect, useRef, useState } from 'react';
import { Camera, ChevronDown, Images, Plus, Trash2, X } from 'lucide-react';
import { api, errorText, type StockProduct } from '../api';
import { Sheet, ErrorNote, Loading } from '../components/ui';
import { operationId } from '../operationId';
import { photoDraft, type Detection, type DraftRow } from '../photoDraft';
import { positiveNumber } from '../preview';
import { useProductSearch } from '../useProductSearch';

const units = { g: 'г', ml: 'мл', pcs: 'шт.' };
type Props = { saved: (rows: (StockProduct & { amount: number })[]) => void };

async function prepare(file: File) {
  const image = new Image();
  image.src = URL.createObjectURL(file);
  try {
    await image.decode();
    const scale = Math.min(1, 1600 / Math.max(image.naturalWidth, image.naturalHeight));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(image.naturalWidth * scale);
    canvas.height = Math.round(image.naturalHeight * scale);
    canvas.getContext('2d')!.drawImage(image, 0, 0, canvas.width, canvas.height);
    return await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob((blob) => (blob ? resolve(blob) : reject()), 'image/jpeg', 0.9),
    );
  } finally {
    URL.revokeObjectURL(image.src);
  }
}

function Thumbnail({ file, remove, disabled }: { file: File; remove: () => void; disabled: boolean }) {
  const [url, setUrl] = useState('');
  useEffect(() => {
    const src = URL.createObjectURL(file);
    setUrl(src);
    return () => URL.revokeObjectURL(src);
  }, [file]);
  return (
    <button
      className="photo-thumb"
      disabled={disabled}
      onClick={remove}
      aria-label={'Убрать фото ' + file.name}
    >
      <img alt="" src={url || undefined} />
      <X size={20} />
    </button>
  );
}

function ProductPicker({ select, close }: { select: (p: StockProduct) => void; close: () => void }) {
  const [query, setQuery] = useState('');
  const { matches, searchError } = useProductSearch(query);
  return (
    <Sheet title="Выберите продукт" close={close}>
      <input
        autoFocus
        type="search"
        aria-label="Поиск по справочнику"
        placeholder="Название продукта"
        maxLength={120}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />
      <ErrorNote text={searchError} />
      {query.trim() && !matches && !searchError && <Loading />}
      {matches?.length === 0 && <p>Попробуйте другое название.</p>}
      {matches?.map((product) => (
        <button className="stock-row" key={product.product_id} onClick={() => select(product)}>
          <span>{product.name}</span>
          {units[product.unit]}
        </button>
      ))}
    </Sheet>
  );
}

export function PhotoInventory({ saved }: Props) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button className="secondary full photo-start" onClick={() => setOpen(true)}>
        <Camera size={20} />
        Сфотографировать продукты
      </button>
      {open && <PhotoSheet saved={saved} close={() => setOpen(false)} />}
    </>
  );
}

function PhotoSheet({ saved, close }: Props & { close: () => void }) {
  const camera = useRef<HTMLInputElement>(null);
  const gallery = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [rows, setRows] = useState<DraftRow[]>();
  const [picker, setPicker] = useState<number>();
  const [progress, setProgress] = useState(0);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [operation] = useState(operationId);
  const controller = useRef<AbortController | null>(null);
  const [choosing, setChoosing] = useState(false);
  useEffect(
    () => () => {
      controller.current?.abort();
      window.kstoluPhotos?.postMessage('clear');
    },
    [],
  );

  async function choose(source: 'camera' | 'gallery') {
    const picker = window.webkit?.messageHandlers?.photos;
    if (!picker) {
      const input = source === 'camera' ? camera : gallery;
      input.current?.click();
      return;
    }
    setChoosing(true);
    setError('');
    try {
      const photos = await picker.postMessage({ source, limit: 5 - files.length });
      const selected = photos.map((encoded, index) => {
        const bytes = Uint8Array.from(atob(encoded), (char) => char.charCodeAt(0));
        return new File([bytes], 'photo-' + (files.length + index + 1) + '.jpg', { type: 'image/jpeg' });
      });
      appendFiles(selected);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setChoosing(false);
    }
  }

  function append(input: HTMLInputElement) {
    const selected = Array.from(input.files ?? []);
    input.value = '';
    appendFiles(selected);
  }

  function appendFiles(selected: File[]) {
    const next = [...files, ...selected];
    if (next.length > 5) {
      setError('Можно выбрать до пяти фото за раз.');
      return;
    }
    setError('');
    setFiles(next);
  }

  async function recognize() {
    setError('');
    const { signal } = (controller.current = new AbortController());
    const results: Detection[] = [];
    try {
      for (const [index, file] of files.entries()) {
        setProgress(index + 1);
        const photo = await prepare(file).catch(() => {
          throw new Error('Не удалось открыть снимок. Выберите другое фото.');
        });
        results.push(...(await api<Detection[]>('/inventory/recognize', 'POST', photo, signal)));
      }
      setRows(photoDraft(results));
    } catch (e) {
      if (!signal.aborted) setError(errorText(e));
    } finally {
      setProgress(0);
    }
  }

  function update(index: number, patch: Partial<DraftRow>) {
    setRows(rows?.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  }

  async function submit() {
    if (!rows || saving) return;
    setSaving(true);
    setError('');
    try {
      const items = rows.map((row) => ({
        product_id: row.product?.product_id,
        amount: positiveNumber(row.amount),
      }));
      saved(await api('/inventory/add', 'POST', { operation_id: operation, items }));
      close();
    } catch (e) {
      setError(errorText(e));
      setSaving(false);
    }
  }

  const valid = rows?.length && rows.every((row) => row.product && (positiveNumber(row.amount) ?? 0) >= 1e-9);
  return (
    <Sheet title={rows ? 'Проверьте продукты' : 'Продукты по фото'} close={() => !saving && close()}>
      <div className="photo-flow">
        {!rows ? (
          <>
            <p>
              До 5 фото. Количество продуктов на всех снимках суммируется. Убирайте уже сфотографированные
              продукты из кадра, чтобы избежать двойного подсчёта.
            </p>
            <input
              hidden
              ref={camera}
              type="file"
              accept="image/*"
              capture="environment"
              onChange={(e) => append(e.target)}
            />
            <input
              hidden
              ref={gallery}
              type="file"
              accept="image/*"
              multiple
              onChange={(e) => append(e.target)}
            />
            <div className="photo-thumbs">
              {files.map((file, i) => (
                <Thumbnail
                  file={file}
                  key={i}
                  disabled={!!progress || choosing}
                  remove={() => {
                    setFiles(files.filter((_, n) => n !== i));
                    setError('');
                  }}
                />
              ))}
            </div>
            {files.length < 5 && !progress && !choosing && (
              <>
                <button className="secondary full" onClick={() => choose('camera')}>
                  <Camera size={20} />
                  Сделать снимок
                </button>
                <button className="secondary full" onClick={() => choose('gallery')}>
                  <Images size={20} />
                  Выбрать из галереи
                </button>
              </>
            )}
            <ErrorNote text={error} />
            {choosing && <Loading />}
            <button
              className="primary full"
              disabled={!files.length || !!progress || choosing}
              onClick={recognize}
            >
              {progress ? 'Распознаём фото ' + progress + ' из ' + files.length + '…' : 'Распознать продукты'}
            </button>
          </>
        ) : (
          <>
            <p>
              {rows.length
                ? 'Количество примерное. Проверьте, сколько добавить в запасы.'
                : 'Список пуст. Добавьте продукты вручную или выберите другие фото.'}
            </p>
            {rows.map((row, i) => (
              <div className="photo-item" key={i}>
                <button disabled={saving} onClick={() => setPicker(i)}>
                  {row.product?.name || row.name + ' · Выберите продукт'} <ChevronDown size={16} />
                </button>
                <label>
                  <input
                    disabled={saving || !row.product}
                    aria-label={'Количество ' + (row.product?.name || row.name)}
                    inputMode="decimal"
                    placeholder="?"
                    value={row.amount}
                    onChange={(e) => update(i, { amount: e.target.value })}
                  />
                  {row.product && units[row.product.unit]}
                </label>
                <button
                  disabled={saving}
                  className="icon-button"
                  aria-label="Удалить продукт"
                  onClick={() => setRows(rows.filter((_, n) => n !== i))}
                >
                  <Trash2 size={18} />
                </button>
              </div>
            ))}
            <button disabled={saving} className="secondary full" onClick={() => setPicker(rows.length)}>
              <Plus size={18} />
              Добавить продукт
            </button>
            {!rows.length && (
              <button className="text-button" onClick={() => setRows(undefined)}>
                Выбрать фото
              </button>
            )}
            <ErrorNote text={error} />
            <button className="primary full" disabled={!valid || saving} onClick={submit}>
              {saving ? 'Добавляем…' : 'Добавить в запасы'}
            </button>
            {picker !== undefined && (
              <ProductPicker
                close={() => setPicker(undefined)}
                select={(product) => {
                  const old = rows[picker];
                  if (old)
                    update(picker, { product, amount: old.product?.unit === product.unit ? old.amount : '' });
                  else setRows([...rows, { product, name: product.name, amount: '' }]);
                  setPicker(undefined);
                }}
              />
            )}
          </>
        )}
        <button className="text-button full" disabled={saving} onClick={close}>
          Отмена
        </button>
      </div>
    </Sheet>
  );
}
