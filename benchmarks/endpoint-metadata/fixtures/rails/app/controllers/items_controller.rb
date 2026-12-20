class ItemsController < ApplicationController
  before_action :authenticate_user!, only: [:create, :destroy]
  skip_before_action :verify_authenticity_token, only: [:index]

  def index
    render json: Item.all, status: :ok
  end

  def show
    item = Item.find(params[:id])
    render json: item
  end

  def create
    item = Item.create!(item_params)
    render json: item, status: :created
  end

  def destroy
    Item.find(params[:id]).destroy
    head :no_content
  end
end
