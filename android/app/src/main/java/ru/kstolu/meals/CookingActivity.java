package ru.kstolu.meals;

import android.content.Intent;
import android.os.Bundle;
import android.view.View;
import android.widget.Button;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

public final class CookingActivity extends Screen {
    private String[] steps;
    private int index;
    private boolean expanded;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        showContent(getLayoutInflater().inflate(R.layout.cooking, findViewById(android.R.id.content), false));
        try {
            JSONObject recipe = new JSONObject(getIntent().getStringExtra("recipe"));
            steps = lines(recipe.getJSONArray("steps"));
            String title = recipe.getString("title");
            String servings = getString(R.string.portions, recipe.getString("servings"));
            String ingredients = String.join("\n", lines(recipe.getJSONArray("ingredients")));
            TextView name = findViewById(R.id.title);
            TextView portions = findViewById(R.id.servings);
            TextView list = findViewById(R.id.ingredients);
            name.setText(title);
            portions.setText(servings);
            list.setText(ingredients);
            findViewById(R.id.share).setOnClickListener(v -> share(title, servings, ingredients));
        } catch (JSONException e) {
            Toast.makeText(this, R.string.bad_recipe, Toast.LENGTH_SHORT).show();
            finish();
            return;
        }

        if (state != null) {
            index = state.getInt("step");
            expanded = state.getBoolean("expanded");
        }
        findViewById(R.id.close).setOnClickListener(v -> finish());
        findViewById(R.id.toggle).setOnClickListener(v -> {
            expanded = !expanded;
            showIngredients();
        });
        findViewById(R.id.previous).setOnClickListener(v -> showStep(index - 1));
        findViewById(R.id.next).setOnClickListener(v -> {
            if (index + 1 == steps.length) finish();
            else showStep(index + 1);
        });
        showStep(index);
        showIngredients();
    }

    private static String[] lines(JSONArray items) throws JSONException {
        if (items.length() == 0) throw new JSONException("Empty recipe");
        String[] result = new String[items.length()];
        for (int i = 0; i < items.length(); i++) result[i] = items.getString(i);
        return result;
    }

    private void showStep(int step) {
        index = step;
        TextView heading = findViewById(R.id.step);
        TextView instruction = findViewById(R.id.instruction);
        ProgressBar progress = findViewById(R.id.progress);
        Button next = findViewById(R.id.next);
        Button previous = findViewById(R.id.previous);
        progress.setMax(steps.length);
        progress.setProgress(step + 1);
        heading.setText(getString(R.string.step, step + 1, steps.length));
        instruction.setText(steps[step]);
        previous.setEnabled(step > 0);
        previous.setAlpha(step == 0 ? 0.45f : 1f);
        next.setText(step + 1 == steps.length ? R.string.finish : R.string.next);
        findViewById(R.id.scroll).scrollTo(0, 0);
    }

    private void showIngredients() {
        Button toggle = findViewById(R.id.toggle);
        toggle.setText(getString(R.string.ingredients_toggle, expanded ? "−" : "+"));
        findViewById(R.id.ingredients).setVisibility(expanded ? View.VISIBLE : View.GONE);
    }

    private void share(String title, String servings, String ingredients) {
        StringBuilder text = new StringBuilder(title).append("\n").append(servings)
                .append("\n\n").append(getString(R.string.ingredients)).append("\n").append(ingredients);
        for (int i = 0; i < steps.length; i++) text.append("\n\n").append(i + 1).append(". ").append(steps[i]);
        Intent send = new Intent(Intent.ACTION_SEND).setType("text/plain")
                .putExtra(Intent.EXTRA_TEXT, text.toString());
        startActivity(Intent.createChooser(send, getString(R.string.share)));
    }

    @Override protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        state.putInt("step", index);
        state.putBoolean("expanded", expanded);
    }
}
