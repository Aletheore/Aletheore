Rails.application.routes.draw do
  get "/health", to: "health#show"
  scope "/api" do
    resources :items, only: [:index, :show, :create, :destroy]
    get "/me", to: "users#me"
  end
end
