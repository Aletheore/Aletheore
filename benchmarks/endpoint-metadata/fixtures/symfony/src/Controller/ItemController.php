<?php

namespace App\Controller;

use Symfony\Component\HttpFoundation\JsonResponse;
use Symfony\Component\HttpFoundation\Response;
use Symfony\Component\Routing\Attribute\Route;
use Symfony\Component\Security\Http\Attribute\IsGranted;

#[Route('/api')]
class ItemController
{
    #[Route('/health', methods: ['GET'])]
    public function health(): Response
    {
        return new Response('ok', 200);
    }

    #[Route('/me', methods: ['GET'])]
    #[IsGranted('IS_AUTHENTICATED_FULLY')]
    public function me(): JsonResponse
    {
        return new JsonResponse([]);
    }

    #[Route('/items', methods: ['POST'])]
    #[IsGranted('ROLE_ADMIN')]
    public function create(CreateItemRequest $request): JsonResponse
    {
        return new JsonResponse([], 201);
    }
}
