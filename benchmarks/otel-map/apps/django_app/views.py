from django.http import JsonResponse


def index(request):
    return JsonResponse({"ok": True})


def health(request):
    return JsonResponse({"ok": True})


def me(request):
    return JsonResponse({"me": True})


def get_user(request, user_id):
    return JsonResponse({"id": user_id})


def user_post(request, user_id, post_id):
    return JsonResponse({"user": user_id, "post": post_id})


def get_file(request, name):
    return JsonResponse({"name": name})


def create_order(request):
    return JsonResponse({"created": True}, status=201)


def list_items(request):
    return JsonResponse({"items": []})


def get_item(request, item_id):
    return JsonResponse({"id": item_id})


def legacy_report(request, year):
    return JsonResponse({"year": year})
