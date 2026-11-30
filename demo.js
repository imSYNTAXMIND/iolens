/* Demo captures: serial port 0x3F8 init + "Hello" and local-APIC MMIO. */
(function (root) {
  "use strict";
  var A = [
    { t: 0.000, op: "OUT", addr: "0x3f8", value: 0x00, width: 1 },
    { t: 0.010, op: "OUT", addr: "0x3fb", value: 0x80, width: 1 },
    { t: 0.020, op: "OUT", addr: "0x3f8", value: 0x01, width: 1 },
    { t: 0.030, op: "OUT", addr: "0x3f9", value: 0x00, width: 1 },
    { t: 0.040, op: "OUT", addr: "0x3fb", value: 0x03, width: 1 },
    { t: 0.050, op: "OUT", addr: "0x3fa", value: 0x01, width: 1 },
    { t: 0.060, op: "OUT", addr: "0x3fb", value: 0x03, width: 1 },
    { t: 0.100, op: "OUT", addr: "0x3f8", value: 0x48, width: 1 },
    { t: 0.110, op: "OUT", addr: "0x3f8", value: 0x65, width: 1 },
    { t: 0.120, op: "OUT", addr: "0x3f8", value: 0x6c, width: 1 },
    { t: 0.130, op: "OUT", addr: "0x3f8", value: 0x6c, width: 1 },
    { t: 0.140, op: "OUT", addr: "0x3f8", value: 0x6f, width: 1 },
    { t: 0.150, op: "OUT", addr: "0x3f8", value: 0x0d, width: 1 },
    { t: 0.160, op: "OUT", addr: "0x3f8", value: 0x0a, width: 1 },
    { t: 0.400, op: "MW", addr: "0xfee00000", value: 0x00000020, width: 4 },
    { t: 0.410, op: "MW", addr: "0xfee00080", value: 0x00000000, width: 4 },
    { t: 0.420, op: "MW", addr: "0xfee00300", value: 0x000c4500, width: 4 },
    { t: 0.430, op: "MR", addr: "0xfee00030", value: 0x00000000, width: 4 }
  ];

  var B = [
    { t: 0.000, op: "OUT", addr: "0x3f8", value: 0x00, width: 1 },
    { t: 0.010, op: "OUT", addr: "0x3fb", value: 0x80, width: 1 },
    { t: 0.020, op: "OUT", addr: "0x3f8", value: 0x01, width: 1 },
    { t: 0.030, op: "OUT", addr: "0x3f9", value: 0x01, width: 1 },
    { t: 0.040, op: "OUT", addr: "0x3fc", value: 0x03, width: 1 },
    { t: 0.060, op: "OUT", addr: "0x3fb", value: 0x03, width: 1 },
    { t: 0.100, op: "OUT", addr: "0x3f8", value: 0x48, width: 1 },
    { t: 0.110, op: "OUT", addr: "0x3f8", value: 0x65, width: 1 },
    { t: 0.120, op: "OUT", addr: "0x3f8", value: 0x6c, width: 1 },
    { t: 0.130, op: "OUT", addr: "0x3f8", value: 0x6c, width: 1 },
    { t: 0.140, op: "OUT", addr: "0x3f8", value: 0x6f, width: 1 },
    { t: 0.145, op: "OUT", addr: "0x3f8", value: 0x21, width: 1 },
    { t: 0.150, op: "OUT", addr: "0x3f8", value: 0x0d, width: 1 },
    { t: 0.160, op: "OUT", addr: "0x3f8", value: 0x0a, width: 1 },
    { t: 0.400, op: "MW", addr: "0xfee00000", value: 0x00000020, width: 4 },
    { t: 0.410, op: "MW", addr: "0xfee00080", value: 0x00000000, width: 4 },
    { t: 0.420, op: "MW", addr: "0xfee00300", value: 0x000c4600, width: 4 },
    { t: 0.430, op: "MR", addr: "0xfee00030", value: 0x00000001, width: 4 }
  ];

  root.IOLENS_DEMO = { A: A, B: B };
})(typeof globalThis !== "undefined" ? globalThis : this);
