import SwiftUI

struct CookingView: View {
    let recipe: CookingRecipe
    @Environment(\.dismiss) private var dismiss
    @State private var step = 0
    @State private var showIngredients = false
    private let green = Color(red: 0.13, green: 0.45, blue: 0.28)
    private let ink = Color(red: 0.14, green: 0.22, blue: 0.18)
    private let mint = Color(red: 0.91, green: 0.95, blue: 0.89)

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Button {
                    dismiss()
                } label: {
                    Label("Закрыть", systemImage: "xmark")
                        .labelStyle(.iconOnly).frame(width: 44, height: 44)
                }
                Spacer()
                Label("к столу", systemImage: "leaf").font(.headline)
                Spacer()
                ShareLink(item: recipe.shareText) {
                    Label("Поделиться рецептом", systemImage: "square.and.arrow.up")
                        .labelStyle(.iconOnly).frame(width: 44, height: 44)
                }
            }
            .foregroundStyle(green)
            .padding(.horizontal, 12)
            .padding(.vertical, 6)

            ProgressView(value: Double(step + 1), total: Double(recipe.steps.count))
                .tint(green).accessibilityLabel("Приготовление").padding(.horizontal, 22)
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    Text(recipe.title).font(.headline).foregroundStyle(.secondary)
                    Text("Шаг \(step + 1) из \(recipe.steps.count)")
                        .font(.title.bold()).foregroundStyle(green).accessibilityAddTraits(.isHeader)
                    Text(recipe.steps[step]).font(.title2.weight(.medium)).lineSpacing(6)
                    DisclosureGroup(isExpanded: $showIngredients) {
                        ForEach(recipe.ingredients.indices, id: \.self) { index in
                            Divider().padding(.vertical, 6)
                            Text(recipe.ingredients[index]).frame(maxWidth: .infinity, alignment: .leading)
                        }
                    } label: {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("Ингредиенты").font(.headline)
                            Text("Порций: \(recipe.servings)").font(.subheadline)
                        }
                    }
                    .tint(green).padding(18).background(mint, in: RoundedRectangle(cornerRadius: 16))
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(22)
            }
            .id(step)
            HStack(spacing: 12) {
                Button {
                    step -= 1
                } label: {
                    Label("Назад", systemImage: "arrow.left").labelStyle(.iconOnly)
                        .frame(width: 54, height: 54).foregroundStyle(green)
                        .background(mint, in: RoundedRectangle(cornerRadius: 14))
                }
                .disabled(step == 0).opacity(step == 0 ? 0.4 : 1)
                let last = step + 1 == recipe.steps.count
                Button {
                    if last { dismiss() } else { step += 1 }
                } label: {
                    Label(last ? "Готово" : "Следующий шаг", systemImage: last ? "checkmark" : "arrow.right")
                        .font(.headline).frame(maxWidth: .infinity, minHeight: 54)
                        .background(green, in: RoundedRectangle(cornerRadius: 14)).foregroundStyle(.white)
                }
            }
            .padding(22)
        }
        .buttonStyle(.plain)
        .foregroundStyle(ink)
        .background(Color(red: 0.976, green: 0.98, blue: 0.965).ignoresSafeArea())
        .preferredColorScheme(.light)
    }
}
