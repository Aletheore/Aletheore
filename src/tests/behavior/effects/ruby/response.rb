class A < ApplicationController
  def show
    cookies[:sid] = { value: "x", secure: true }  # effect: cookie sid
    bag.render(status: :not_found)  # not an effect
    render json: {}, status: :not_found  # effect: status 404
  end
  def go
    redirect_to "/login"  # effect: redirect /login
  end
end
