import { useEffect, useState } from 'react';
import { ChefHat, Clock3, MessageCircle } from 'lucide-react';
import { api, difficulties, errorText, money, number } from '../api';
import type { Recipe, Discuss } from '../api';
import { BackHeader, ErrorNote, ExternalLink, FoodImage, Loading, useRestoreScroll } from '../components/ui';
import { mealTotals, ingredientAmount, cookingTime, servingDescription } from '../preview';
import { Nutrition } from '../components/ui';
import { RecipeStorePrices } from './RecipeStorePrices';

function amountLabel(item: Recipe['ingredients'][number], servings: number) {
  const amount = ingredientAmount(item.amount == null ? null : item.amount * servings);
  return `${amount} ${{ g: 'г', ml: 'мл', pcs: 'шт.' }[item.unit] || item.unit}`;
}

function CookingButton({ recipe, servings }: { recipe: Recipe; servings: number }) {
  const host = window as Window & {
    webkit?: { messageHandlers?: { cook?: { postMessage: (recipe: object) => void } } };
  };
  const cook = host.webkit?.messageHandlers?.cook;
  if (location.protocol !== 'kstolu:' || !cook || !recipe.steps.length) return null;
  return (
    <button
      className="secondary"
      onClick={() =>
        cook.postMessage({
          title: recipe.title,
          servings: number(servings, 3),
          ingredients: recipe.ingredients.map((item) => `${item.name} — ${amountLabel(item, servings)}`),
          steps: recipe.steps,
        })
      }
    >
      <ChefHat size={18} />
      Готовить
    </button>
  );
}

export function RecipeDetail({
  id,
  back,
  discuss,
  servings = 1,
}: {
  id: string;
  back: string;
  discuss: Discuss;
  servings?: number;
}) {
  const [recipe, setRecipe] = useState<Recipe>();
  const [error, setError] = useState('');
  useEffect(() => {
    let alive = true;
    api<Recipe>(`/recipes/${id}`)
      .then((v) => alive && setRecipe(v))
      .catch((e) => alive && setError(errorText(e)));
    return () => {
      alive = false;
    };
  }, [id]);
  useRestoreScroll(Boolean(recipe));
  return (
    <>
      <BackHeader title="Рецепт" back={back}>
        {recipe && <CookingButton recipe={recipe} servings={servings} />}
      </BackHeader>
      <ErrorNote text={error} />
      {!recipe ? (
        !error && <Loading />
      ) : (
        <>
          <FoodImage className="recipe-hero" src={recipe.image_url} alt={recipe.title} />
          <div className="page-content recipe-detail">
            <h1>{recipe.title}</h1>
            <div className="recipe-meta">
              <span>
                <Clock3 size={16} />
                {cookingTime(recipe.total_minutes)}
              </span>
              <span>{difficulties[recipe.difficulty]}</span>
              <span>≈ {money(recipe.cost.mean_rub * servings)}</span>
            </div>
            <p className="base-serving">Порций: {number(servings, 3)}</p>
            <Nutrition value={mealTotals(recipe, String(servings))} />
            <section>
              <h2>Ингредиенты</h2>
              <ul className="ingredients">
                {recipe.ingredients.map((i, index) => (
                  <li key={`${i.product_id}:${index}`}>
                    <span>{i.name}</span>
                    <strong>{amountLabel(i, servings)}</strong>
                  </li>
                ))}
              </ul>
            </section>
            <RecipeStorePrices key={`${id}:${servings}`} id={id} servings={servings} />
            <section>
              <h2>Как приготовить</h2>
              <ol className="steps">
                {recipe.steps.map((step, i) => (
                  <li key={i}>
                    <span>{i + 1}</span>
                    <p>{step}</p>
                  </li>
                ))}
              </ol>
            </section>
            <section>
              <h2>Полезно знать</h2>
              <p>Одна порция: {servingDescription(recipe.base_serving)}</p>
              <p>{recipe.restrictions || 'Особенности состава не указаны.'}</p>
              {recipe.equipment.length > 0 && (
                <p>
                  <strong>Понадобится:</strong> {recipe.equipment.join(', ')}.
                </p>
              )}
              <p>Активное время: {recipe.active_minutes} мин.</p>
              <ExternalLink href={recipe.source_url}>Первоисточник рецепта</ExternalLink>
            </section>
            <button
              className="primary full"
              onClick={() =>
                discuss('Хочу обсудить этот рецепт.', [{ kind: 'recipe', id, title: recipe.title, servings }])
              }
            >
              <MessageCircle size={18} />
              Обсудить рецепт
            </button>
          </div>
        </>
      )}
    </>
  );
}
