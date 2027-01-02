class A < ApplicationController
  before_action :authenticate_user!  # effect: login authenticate_user!
  skip_before_action :verify_authenticity_token  # effect: csrf off
  before_action :set_title  # not an effect
  def show
    return head(:forbidden) unless current_user.admin?  # effect: role admin?
  end
end
