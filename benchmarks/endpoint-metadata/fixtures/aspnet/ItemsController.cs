using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;

namespace Demo.Controllers;

[ApiController]
[Route("api/[controller]")]
public class ItemsController : ControllerBase
{
    [HttpGet]
    [AllowAnonymous]
    public ActionResult<List<Item>> List() => Ok(new List<Item>());

    [HttpGet("{id}")]
    [Authorize]
    public ActionResult<Item> Get(int id) => Ok(new Item());

    [HttpPost]
    [Authorize(Roles = "Admin")]
    [ProducesResponseType(StatusCodes.Status201Created)]
    public ActionResult<Item> Create([FromBody] CreateItemRequest request) => Created("", new Item());

    [HttpDelete("{id}")]
    [Authorize(Policy = "CanDelete")]
    [ProducesResponseType(StatusCodes.Status204NoContent)]
    public IActionResult Delete(int id) => NoContent();

    [HttpGet("ping")]
    public string Ping() => "pong";
}
