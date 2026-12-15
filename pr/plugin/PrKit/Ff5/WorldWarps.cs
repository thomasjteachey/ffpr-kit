using PrKit.Events;

namespace PrKit.Ff5
{
    static class WorldWarps
    {
        // E0/E1/E3 use all eight bits of X on world maps. Interior maps pack facing into its top two bits.
        // Older port packages only contain a nearby PR entrance. The original event bytes still give the exact cell.
        internal static (int X, int Y)? Cell(SnesEventPackage package, SnesEventInstr instruction,
                                             int snesMap, SnesEventPackage.PrRoom room)
        {
            if (package.Game != "ff5" || snesMap < 0 || snesMap >= 5 || room == null
                || (instruction.Code != 0xE0 && instruction.Code != 0xE1 && instruction.Code != 0xE3)
                || !Game.Require(PrGame.FF5)) return null;

            return (package.Byte(instruction.Addr + 3) + room.Dx, package.Byte(instruction.Addr + 4) + room.Dy);
        }
    }
}
