using Xunit;
public class CanceladoSinAvisoTests
{
    static readonly DateOnly Hoy = new(2026, 11, 26);
    static Datos Caso(bool cancelado, int dias) => new(
        [new Contrato(Guid.NewGuid(), "C-001", "Demo", "qa@example.com", Hoy.AddDays(dias), cancelado)], []);

    [Fact]
    [Trait("Criterio", "REN-001")]
    public void CanceladoNoGeneraAviso()
    {
        var datos = Caso(true, 7);
        Renovaciones.Evaluar(datos, Hoy);
        Assert.Empty(datos.Avisos);
    }
}
