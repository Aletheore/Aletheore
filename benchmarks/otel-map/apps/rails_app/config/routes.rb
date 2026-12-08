Rails.application.routes.draw do
  root to: "pages#index"
  get "/health", to: "pages#health"
  get "/users/me", to: "users#me"
  get "/users/:id", to: "users#show", constraints: { id: /\d+/ }
  match "/users/:uid/posts/:pid", to: "users#post", via: [:get, :delete]
  get "/files/*name", to: "pages#file"
  post "/orders", to: "orders#create"
  namespace :api do
    namespace :v1 do
      resources :items, only: [:index, :show]
    end
  end
end
