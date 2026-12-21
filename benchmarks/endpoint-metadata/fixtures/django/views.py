from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response


@api_view(["GET"])
@permission_classes([AllowAny])
def health(request):
    return Response({"ok": True})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request):
    return Response({})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def create_item(request):
    return Response({}, status=201)


@api_view(["GET"])
def plain(request):
    return Response({})
